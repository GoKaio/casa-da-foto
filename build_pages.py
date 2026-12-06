import argparse
from pathlib import Path
from shutil import copy2

ROOT = Path(__file__).resolve().parent
TABS = ("acesso", "atividades", "clientes", "dados", "design", "download", "fotos", "historico", "prazo", "selecao")


def build_pages():
    for tab in TABS:
        page = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Configurações da galeria | Casa da Foto Studio</title>
  <script>window.location.replace('/galeria-config.html' + window.location.search + '#{tab}');</script>
</head>
<body>
  <a href="/galeria-config.html#{tab}">Abrir configurações da galeria</a>
</body>
</html>
"""
        (ROOT / f"galeria-{tab}.html").write_text(page, encoding="utf-8")


def build_static():
    dist = ROOT / "dist"
    if dist.resolve() != dist:
        raise ValueError("dist deve ser uma pasta do projeto")
    dist.mkdir(exist_ok=True)
    filenames = ("styles.css", "portal.css", "vitrine.css", "app.js", "clientes.js", "projetos.js",
                 "vitrine.js", "vitrine-admin.js", "anti-print.js", "gallery-zip.js", "favicon.ico")
    sources = sorted(ROOT.glob("*.html")) + [ROOT / name for name in filenames]
    for folder in ("images", "logo"):
        sources.extend(
            path for path in (ROOT / "assets" / folder).glob("*")
            if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}
        )
    for source in sources:
        if not source.is_file() or source.resolve() != source:
            raise ValueError(f"Arquivo estático inválido: {source.name}")
        target = dist / source.relative_to(ROOT)
        if target.resolve() != target:
            raise ValueError(f"Destino estático inválido: {target.name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        copy2(source, target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--vercel", action="store_true")
    if parser.parse_args().vercel:
        build_static()
    else:
        build_pages()
