"""Shared existing JSON/JSON5 configuration reader; no configuration evaluation."""
import json
from pathlib import Path
import shutil
import subprocess


def config_object(raw):
    """Parse JSON directly, or JSON5 with an available JSON5 library; never eval."""
    text = raw.decode('utf-8')
    try:
        value = json.loads(text)
    except json.JSONDecodeError as original:
        try:
            import json5
        except ImportError:
            node = shutil.which('node')
            sdk_node = Path('/Applications/DevEco-Studio.app/Contents/tools/node/bin/node')
            if node is None and sdk_node.is_file():
                node = str(sdk_node)
            if node is None:
                raise ValueError('JSON5 requires an available json5 library and Node.js or Python') from original
            code = (
                'const fs=require("fs");let parser;'
                'for(const base of process.argv.slice(1)){try{'
                'parser=require(require.resolve("json5",{paths:[base]}));break;}catch(e){}}'
                'if(!parser)throw new Error("json5 parser unavailable");'
                'process.stdout.write(JSON.stringify(parser.parse(fs.readFileSync(0,"utf8"))));')
            bases = [str(Path(node).resolve().parent),
                     '/Applications/DevEco-Studio.app/Contents/tools/hvigor/hvigor-ohos-plugin',
                     '/Applications/DevEco-Studio.app/Contents/tools/node/lib/node_modules/@deveco/deveco-code']
            result = subprocess.run([node, '-e', code, *bases], input=text, capture_output=True,
                                    text=True, timeout=20, check=False)
            if result.returncode or result.stderr:
                raise ValueError('JSON5 parse failed or parser unavailable') from original
            value = json.loads(result.stdout)
        else:
            value = json5.loads(text)
    if not isinstance(value, dict):
        raise ValueError('Configuration must be an object')
    return value
