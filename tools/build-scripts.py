#!/usr/bin/env python3
"""Generiert install-newspaper-lxc.sh und update-newspaper-lxc.sh aus
templates/ + payload/ (Single Source of Truth).

Die generierten Scripte bleiben bewusst Ein-Datei-Scripte (fuer
`bash -c "$(curl ...)"`), die App liegt aber nur EINMAL unter payload/app/.

Aufruf:
    python3 tools/build-scripts.py           # schreibt beide Scripte
    python3 tools/build-scripts.py --check   # prueft nur, ob sie aktuell sind
"""
import base64
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAYLOAD = ROOT / "payload"
EOF = "ZEITUNG_FILE_EOF"
B64_EOF = "ZEITUNG_B64_EOF"

APP_ORDER = [
    "app/main.py",
    "app/db.py",
    "app/generator.py",
    "app/catalog.py",
    "app/local_news.py",
    "app/run_generate.py",
    "app/requirements.txt",
    "app/templates/admin.html",
    "app/templates/front_page.html",
    "app/templates/article.html",
    "app/templates/print.html",
    "app/templates/archiv.html",
    "app/templates/_head_extra.html",
    "app/templates/_reader_controls.html",
    "app/static/style.css",
    "app/static/admin.css",
    "app/static/swipe.js",
    "app/static/theme.js",
    "app/static/admin.js",
    "app/static/read.js",
    "app/static/manifest.json",
]
ICONS = ["app/static/icon-192.png", "app/static/icon-512.png"]
SYSTEMD = [
    "systemd/zeitung-web.service",
    "systemd/zeitung-generate.service",
    "systemd/zeitung-generate.timer",
]


def heredoc(rel):
    content = (PAYLOAD / rel).read_text(encoding="utf-8")
    assert EOF not in content, f"{rel} enthält die Heredoc-Endmarke"
    return f"cat > \"$STAGE/{rel}\" <<'{EOF}'\n{content.rstrip(chr(10))}\n{EOF}"


def icon_block(rel):
    data = (PAYLOAD / rel).read_bytes()
    b64 = base64.b64encode(data).decode("ascii")
    wrapped = "\n".join(b64[i:i + 76] for i in range(0, len(b64), 76))
    return f"base64 -d > \"$STAGE/{rel}\" <<'{B64_EOF}'\n{wrapped}\n{B64_EOF}"


def check_payload_complete():
    expected = set(APP_ORDER) | set(ICONS)
    actual = {
        str(p.relative_to(PAYLOAD))
        for p in (PAYLOAD / "app").rglob("*")
        if p.is_file()
    }
    missing = expected - actual
    extra = actual - expected
    if missing:
        sys.exit(f"FEHLER: Dateien fehlen im Payload: {sorted(missing)}")
    if extra:
        sys.exit(
            "FEHLER: Unbekannte Dateien unter payload/app/ (bitte in APP_ORDER "
            f"in tools/build-scripts.py aufnehmen): {sorted(extra)}"
        )
    for rel in SYSTEMD + ["container-install.sh", "update-in-container.sh"]:
        if not (PAYLOAD / rel).is_file():
            sys.exit(f"FEHLER: Datei fehlt: payload/{rel}")


def app_block():
    parts = [heredoc(rel) for rel in APP_ORDER]
    parts += [icon_block(rel) for rel in ICONS]
    return "\n".join(parts)


def systemd_block(extra_file):
    parts = [heredoc(rel) for rel in SYSTEMD]
    parts.append(heredoc(extra_file))
    return "\n".join(parts)


def render(template_name, replacements):
    text = (ROOT / "templates" / template_name).read_text(encoding="utf-8")
    for marker, block in replacements.items():
        assert marker in text, f"{template_name}: Platzhalter {marker} fehlt"
        text = text.replace(marker, block)
    return text


def generate():
    check_payload_complete()
    install = render(
        "install.template.sh",
        {
            "@@APP_BLOCK@@": app_block(),
            "@@SYSTEMD_AND_CONTAINER_BLOCK@@": systemd_block("container-install.sh"),
        },
    )
    update = render(
        "update.template.sh",
        {
            "@@APP_BLOCK@@": app_block(),
            "@@SYSTEMD_AND_UPDATE_BLOCK@@": systemd_block("update-in-container.sh"),
        },
    )
    return {
        "install-newspaper-lxc.sh": install,
        "update-newspaper-lxc.sh": update,
    }


def main():
    generated = generate()
    if "--check" in sys.argv:
        stale = [
            name for name, content in generated.items()
            if not (ROOT / name).is_file() or (ROOT / name).read_text(encoding="utf-8") != content
        ]
        if stale:
            print(f"VERALTET: {', '.join(stale)} - bitte 'python3 tools/build-scripts.py' ausführen.")
            return 1
        print("OK: install-newspaper-lxc.sh und update-newspaper-lxc.sh sind aktuell.")
        return 0
    for name, content in generated.items():
        (ROOT / name).write_text(content, encoding="utf-8")
        print(f"geschrieben: {name} ({content.count(chr(10)) + 1} Zeilen)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
