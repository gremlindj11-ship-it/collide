"""Bundle the Python modules the web app needs into web/py.zip (run before publishing the site)."""
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["__init__.py", "core.py", "quality.py", "setorder.py", "webcore.py",
         "intel/__init__.py", "intel/pair.py", "intel/intent.py", "intel/rhythm.py", "intel/styles.py",
         "explore/__init__.py", "explore/assist.py", "explore/transitions.py"]

with zipfile.ZipFile(ROOT / "web" / "py.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for f in FILES:
        z.write(ROOT / "collide" / f, "collide/" + f)
    z.write(ROOT / "LICENSE", "collide/LICENSE")
print("web/py.zip:", len(FILES), "modules")
