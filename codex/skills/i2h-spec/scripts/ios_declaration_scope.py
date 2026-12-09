"""Load the declaration parser shared by the installed Spec and Execute skills."""
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


PARSER_PATH = Path(__file__).resolve().parents[2] / "i2h-execute/scripts/lib/ios_swift_declaration_scope.py"
name = "_i2h_swift_declaration_scope_" + sha256(str(PARSER_PATH).encode()).hexdigest()
parser = sys.modules.get(name)
if parser is None:
    spec = spec_from_file_location(name, PARSER_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"Swift declaration parser is unavailable: {PARSER_PATH}")
    parser = module_from_spec(spec)
    sys.modules[name] = parser
    try:
        spec.loader.exec_module(parser)
    except (ImportError, OSError, SyntaxError):
        del sys.modules[name]
        raise

SwiftSource = parser.SwiftSource
view_kind = parser.view_kind
lex_swift = parser.lex_swift
