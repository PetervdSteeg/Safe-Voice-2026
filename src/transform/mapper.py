# src/transform/mapper.py

import hashlib
import pandas as pd
import re
import os 
import yaml 
from datetime import datetime, timezone
from typing import List, Tuple
from io import StringIO

# --- Configuration ---
# Define the expected location of the YML mapping file
YML_MAPPING_PATH = os.path.join("config", "yml_mapping.yml")

# Define the intermediate data path for .nt files
# This is where the RDF files will be stored before ingestion
INTERMEDIATE_DIR = os.path.join("data", "intermediate")

# ---------- Utility functions ----------

def safe_str(x):
    """Return a clean string or empty string if NaN/None, stripping whitespace."""
    # pd.isna also covers pd.NA (missing Int64) and NaT (missing date), which str() would
    # turn into the text "<NA>" / "NaT" and write into the graph as a real value.
    if isinstance(x, (list, dict, tuple, set)):
        return str(x) if len(x) else ""
    if x is None or pd.isna(x):
        return ""
    if isinstance(x, pd.Timestamp):
        # xsd:date wants 2026-02-03, not "2026-02-03 00:00:00"
        return x.date().isoformat() if x == x.normalize() else x.isoformat()
    s = str(x).strip()
    return s if s else ""

PLACEHOLDER_RE = re.compile(r"\$\(([^)]+)\)")

def substitute_placeholders(template: str, row: pd.Series) -> str:
    """Replace $(Column_Name) in template with the corresponding row values."""
    def repl(match):
        col = match.group(1)
        return safe_str(row.get(col, "")) 
    return PLACEHOLDER_RE.sub(repl, template)

def placeholders_of(template) -> list:
    """Column names used by a template, e.g. 'ex:victim_$(a)' -> ['a']."""
    return PLACEHOLDER_RE.findall(str(template or ""))


def foreach_items(row, column) -> list:
    """The list held by a column (a multi-select field), or [] when it is missing or empty."""
    value = row.get(column) if column else None
    if isinstance(value, (list, tuple)):
        return [v for v in value if v not in (None, "")]
    return []


def item_context(row, item, n: int) -> dict:
    """Values a "foreach" mapping can use besides the columns of the row:
    $(n) the position (1, 2, ...), $(item) a plain value, $(item.key) one key of a {key: value} item."""
    ctx = dict(row.to_dict() if hasattr(row, "to_dict") else row)
    ctx["n"] = n
    if isinstance(item, dict):
        for key, value in item.items():
            ctx[f"item.{key}"] = value
    else:
        ctx["item"] = item
    return ctx


def has_any_value(row: pd.Series, columns) -> bool:
    """True if at least one of the columns has a value (used by "when_any" in the mapping)."""
    return any(safe_str(row.get(c, "")) for c in (columns or []))


def all_filled(template, row: pd.Series) -> bool:
    """False if a placeholder in the template is empty: a half-empty IRI like ex:victim_ is never written."""
    return all(safe_str(row.get(c, "")) for c in placeholders_of(template))


def normalize_datetime(value: str) -> str:
    """xsd:dateTime needs a time part: 2026-01-05 becomes 2026-01-05T00:00:00."""
    return value + "T00:00:00" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else value


def expand_prefixed(iri_or_curie: str, prefixes: dict) -> str:
    """Expand CURIE like schema:Person using prefixes dict to full IRI."""
    iri_or_curie = iri_or_curie.strip()
    if iri_or_curie.startswith("<") and iri_or_curie.endswith(">"):
        return iri_or_curie[1:-1]
    if ":" in iri_or_curie:
        prefix, local = iri_or_curie.split(":", 1)
        if prefix in prefixes:
            return prefixes[prefix] + local
    return iri_or_curie

def escape_literal(value: str) -> str:
    """Escape value for N-Triples literal."""
    # Escape backslashes first, then quotes, newlines, etc.
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")

def is_prefixed_resource(value: str, prefixes: dict) -> bool:
    """Decide if value should be treated as IRI or literal."""
    value = value.strip()
    for prefix in prefixes.keys():
        if value.startswith(prefix + ":"):
            return True
    return False

# --- Function to Load Mapping ---

def _included_paths(yml_path, yml):
    base = os.path.dirname(yml_path)
    return [os.path.join(base, name) for name in (yml.get("include") or [])]


def mapping_version(yml_path=YML_MAPPING_PATH) -> str:
    """Short fingerprint of all mapping files, recorded in the provenance of every record."""
    digest = hashlib.sha256()
    with open(yml_path, "rb") as f:
        raw = f.read()
    digest.update(raw)
    for part_path in _included_paths(yml_path, yaml.safe_load(raw) or {}):
        with open(part_path, "rb") as f:
            digest.update(f.read())
    return digest.hexdigest()[:12]


def load_mapping_config(yml_path=YML_MAPPING_PATH):
    """Loads YARRRML prefixes and mappings from the file system."""
    
    # print(f"[INFO] Loading YARRRML mapping from: {yml_path}")
    
    try:
        with open(yml_path, "r", encoding="utf-8") as f:
            yml = yaml.safe_load(f)
    except FileNotFoundError:
        raise FileNotFoundError(f"YARRRML mapping file not found at: {yml_path}. Check project structure.")

    prefixes = dict(yml.get("prefixes", {}) or {})
    mappings = dict(yml.get("mappings", {}) or {})

    # "include:" lists further mapping files (relative to this one): the core HDS mapping and the
    # application mapping. A mapping name may only be defined once.
    for part_path in _included_paths(yml_path, yml):
        with open(part_path, "r", encoding="utf-8") as f:
            part = yaml.safe_load(f) or {}
        for key, value in (part.get("prefixes") or {}).items():
            prefixes.setdefault(key, value)
        for name, cfg in (part.get("mappings") or {}).items():
            if name in mappings:
                raise ValueError(f"Mapping {name!r} is defined twice (see {part_path}).")
            mappings[name] = cfg

    if "rdf" not in prefixes:
        prefixes["rdf"] = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
        
    return prefixes, mappings


# --- RDF Generation Logic ---

def _po_triples(subj, po, ctx, prefixes) -> list:
    """Triples for one predicate-object entry (it may itself be repeated with "foreach")."""
    if not po:
        return []
    if isinstance(po, dict):
        # {p: predicate, o: object, datatype: ..., when_any: [columns], foreach: column}
        if po.get("p") is None or po.get("o") is None:
            return []
        pred_raw, obj_raw, datatype_raw = po["p"], po["o"], po.get("datatype")
        if po.get("foreach"):
            out = []
            for n, item in enumerate(foreach_items(ctx, po["foreach"]), start=1):
                inner = {k: v for k, v in po.items() if k != "foreach"}
                out.extend(_po_triples(subj, inner, item_context(ctx, item, n), prefixes))
            return out
        if po.get("when_any") and not has_any_value(ctx, po["when_any"]):
            return []
    elif len(po) < 2:
        return []
    else:
        pred_raw = po[0]
        obj_raw = po[1]
        datatype_raw = po[2] if len(po) > 2 else None
    obj_raw = str(obj_raw)
    if not all_filled(obj_raw, ctx):
        return []

    # Predicate expansion
    pred_iri = prefixes["rdf"] + "type" if pred_raw == "a" else expand_prefixed(pred_raw, prefixes)
    pred = f"<{pred_iri}>"

    # Object substitution/expansion
    obj_template_sub = substitute_placeholders(obj_raw, ctx).strip()
    if obj_template_sub == "":
        return []

    if is_prefixed_resource(obj_raw, prefixes):
        obj = f"<{expand_prefixed(obj_template_sub, prefixes)}>"
    else:
        lit = escape_literal(obj_template_sub)
        if datatype_raw:
            dt_iri = expand_prefixed(datatype_raw, prefixes)
            if dt_iri.endswith("#dateTime"):
                lit = escape_literal(normalize_datetime(obj_template_sub))
            obj = f"\"{lit}\"^^<{dt_iri}>"
        else:
            obj = f"\"{lit}\""
    return [f"{subj} {pred} {obj} ."]


def _mapping_triples(map_cfg, ctx, prefixes) -> list:
    """All triples of one mapping for one row (or one item of a foreach)."""
    subj_template = map_cfg.get("s")
    if not subj_template:
        return []
    # "when_any": only write this resource if the record has a value for one of the columns.
    if map_cfg.get("when_any") and not has_any_value(ctx, map_cfg["when_any"]):
        return []
    if not all_filled(subj_template, ctx):
        return []
    subj_iri = expand_prefixed(substitute_placeholders(subj_template, ctx), prefixes)
    if not subj_iri:
        return []
    subj = f"<{subj_iri}>"
    triples = []
    for po in map_cfg.get("po", []):
        triples.extend(_po_triples(subj, po, ctx, prefixes))
    return triples



def generate_triples(df: pd.DataFrame) -> str:
    """
    Generates N-Triples RDF string from a DataFrame using the YARRRML mapping.
    Returns the full string content.
    """
    
    # 1. Load configuration dynamically
    prefixes, mappings = load_mapping_config()

    # Provenance values the pipeline itself knows (not form fields).
    df = df.copy()
    df["meta_generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    df["meta_mapping_version"] = mapping_version()

    n_triples = []
    
    # 2. Iterate over the DataFrame
    for idx, row in df.iterrows():
        for map_name, map_cfg in mappings.items():
            # "foreach: column": the column holds a list (a multi-select field); the mapping is applied
            # once per item, with $(n), $(item) and $(item.key) available.
            if map_cfg.get("foreach"):
                contexts = [item_context(row, item, n)
                            for n, item in enumerate(foreach_items(row, map_cfg["foreach"]), start=1)]
            else:
                contexts = [row]
            for ctx in contexts:
                n_triples.extend(_mapping_triples(map_cfg, ctx, prefixes))

    return "\n".join(n_triples)


# File Writing Function ---

def save_triples_to_file(df: pd.DataFrame, filename: str = "output.nt") -> str:
    """
    Generates triples from the DataFrame and saves them to the intermediate directory.
    
    Args:
        df: The Cleaned Pandas DataFrame.
        filename: The name of the output file (e.g., 'batch_01.nt').
        
    Returns:
        str: The absolute path to the generated file.
    """
    # 0. The file name must be a plain name, and the final path must stay inside the
    #    intermediate directory (stops names like "../../x.nt", W3-04).
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.nt", filename):
        raise ValueError(f"Unsafe output filename: {filename!r}")
    base = os.path.realpath(INTERMEDIATE_DIR)
    if os.path.commonpath([base, os.path.realpath(os.path.join(INTERMEDIATE_DIR, filename))]) != base:
        raise ValueError(f"Output path escapes {INTERMEDIATE_DIR}: {filename!r}")

    # 1. Ensure intermediate directory exists
    os.makedirs(INTERMEDIATE_DIR, exist_ok=True)
    
    # 2. Generate the content
    rdf_content = generate_triples(df)
    
    if not rdf_content:
        print(f"[WARN] No triples generated for {filename}.")
        return None

    # 3. Write to file
    output_path = os.path.join(INTERMEDIATE_DIR, filename)
    
    try:
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(rdf_content)
            # Add a final newline if missing, good practice for .nt files
            if not rdf_content.endswith("\n"):
                f.write("\n")
                
        print(f"[SUCCESS] RDF triples saved to: {output_path}")
        return output_path
        
    except IOError as e:
        print(f"[ERROR] Failed to write RDF file: {e}")
        raise e