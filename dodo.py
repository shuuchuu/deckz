from pathlib import Path

DOIT_CONFIG = {
    "backend": "json",
    "default_tasks": ["check"],
    "dep_file": ".doit.json",
    "verbosity": 2,
}


def task_check():
    return {
        "actions": [
            "uv run ruff check src/deckz tests studioz/src studioz/tests",
            "uv run ruff format --check src/deckz tests studioz/src studioz/tests",
            "uv run pyrefly check src/deckz tests studioz/src studioz/tests",
            # The layers and boundaries of docs/architecture/, `[tool.importlinter]`.
            "uv run lint-imports --no-logo",
        ],
    }


def task_test():
    return {
        "actions": [
            "uv run pytest -n auto",
        ],
    }


def task_vendor():
    """Copy the JavaScript studioz serves, pinned in studioz/package.json."""

    modules = Path("studioz/node_modules")
    vendor = Path("studioz/src/studioz/static/vendor")
    pdfjs = modules / "pdfjs-dist"
    files = {
        modules / "htmx.org/dist/htmx.min.js": vendor / "htmx.min.js",
        pdfjs / "LICENSE": vendor / "pdfjs/LICENSE",
        pdfjs / "build/pdf.min.mjs": vendor / "pdfjs/pdf.min.mjs",
        pdfjs / "build/pdf.worker.min.mjs": vendor / "pdfjs/pdf.worker.min.mjs",
        pdfjs / "web/pdf_viewer.mjs": vendor / "pdfjs/web/pdf_viewer.mjs",
        pdfjs / "web/pdf_viewer.css": vendor / "pdfjs/web/pdf_viewer.css",
        # A lab notebook's math: MathJax 3's single file, its SVG output
        # needing no font to fetch from a sandboxed page (`notebook.html`).
        # Kept over MathJax 4, which renders the same but fetches its glyph
        # ranges (\mathbb, \mathcal…) and TeX extensions at run time: some
        # 50 files, 10 MB to vendor, and loader paths to point at them.
        modules / "mathjax/LICENSE": vendor / "mathjax/LICENSE",
        modules / "mathjax/es5/tex-svg-full.js": vendor / "mathjax/tex-svg-full.js",
    }

    # CodeMirror is dozens of small modules: one bundle of what
    # studioz/codemirror.mjs exports. They're all MIT, by the same author.
    files[modules / "@codemirror/view/LICENSE"] = vendor / "codemirror/LICENSE"
    codemirror = vendor / "codemirror/codemirror.min.mjs"

    def copy() -> None:
        from shutil import copyfile, copytree, rmtree

        rmtree(vendor, ignore_errors=True)
        for source, target in files.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(source, target)
        # What pdf_viewer.css references.
        copytree(pdfjs / "web/images", vendor / "pdfjs/web/images")

    return {
        "actions": [
            "npm ci --prefix studioz --no-audit --no-fund",
            copy,
            "studioz/node_modules/.bin/esbuild studioz/codemirror.mjs --bundle"
            f" --format=esm --minify --log-level=warning --outfile={codemirror}",
        ],
        "file_dep": [
            "studioz/package.json",
            "studioz/package-lock.json",
            "studioz/codemirror.mjs",
        ],
        "targets": [str(target) for target in [*files.values(), codemirror]],
    }


def task_install_hooks():
    import subprocess

    def unset_hooks_path():
        # Projects generated before the switch to prek pointed git at .githooks,
        # and prek refuses to install while core.hooksPath is set.
        subprocess.run(["git", "config", "--unset-all", "core.hooksPath"], check=False)

    return {
        "actions": [unset_hooks_path, "uv run prek install"],
    }


def task_build_and_push_docker_image():
    return {
        "actions": [
            "docker build -t shuuchuu/deckz-ci .",
            "docker push shuuchuu/deckz-ci:latest",
        ],
    }
