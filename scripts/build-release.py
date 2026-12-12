"""Build the three GitHub Release assets in a new directory outside the checkout."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import zipfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from vmsetup import release

version, destination = sys.argv[1:]
release.number(version)
output = Path(destination).resolve()
if output == root or root in output.parents:
    sys.exit('请将发行包输出到仓库之外的新目录。')
output.mkdir(mode=0o700)
archive = output / release.PACKAGE
with zipfile.ZipFile(archive, 'w') as bundle:
    for filename in sorted(release.FILES):
        path = root / filename
        if path.resolve() != path:
            sys.exit('发行包不能包含符号链接。')
        item = zipfile.ZipInfo(filename)
        item.external_attr = 0o100600 << 16
        payload = (version + '\n').encode() if filename == 'VERSION' else path.read_bytes()
        bundle.writestr(item, payload, compress_type=zipfile.ZIP_DEFLATED)
manifest = dict(version=version, sha256=sha256(archive.read_bytes()).hexdigest())
(output / 'release.json').write_text(json.dumps(manifest) + '\n')
bootstrap = """#!/bin/sh
set -eu
/usr/bin/xcode-select -p >/dev/null 2>&1 && /usr/bin/python3 -I -B -c 'import sys; sys.exit(sys.version_info < (3,9))' || {
  echo '需 Apple Command Line Tools 的 Python 3.9+。请先运行 xcode-select --install，完成后重试。' >&2
  exit 1
}
exec /usr/bin/python3 -I -B - <<'ASVM_PY'
"""
(output / 'install.sh').write_text(bootstrap + (root / 'vmsetup/release.py').read_text() + 'ASVM_PY\n')
print(json.dumps(manifest))
