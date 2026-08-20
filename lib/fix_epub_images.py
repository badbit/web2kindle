#!/usr/bin/env python3
"""Repara los recursos de imagen de un ePub generado a partir de HTML renderizado.

Cuando el HTML de entrada trae las imágenes como `data:` URI (lo que hace
single-file), percollate las extrae a archivos con extensión `.image` y las
declara en el OPF con `media-type="image"`, que no es un tipo MIME válido.
El ePub resultante no valida y los lectores —Amazon incluido— pueden descartar
las imágenes sin avisar.

Este script detecta el formato real por los primeros bytes, renombra cada
recurso con su extensión correcta, corrige el `media-type` del OPF y reescribe
las referencias en el XHTML. No toca nada más del paquete.

Uso: fix_epub_images.py <archivo.epub>
Imprime el número de recursos corregidos.
"""

import os
import re
import shutil
import sys
import tempfile
import zipfile

# Firmas suficientes para lo que aparece en la web. El orden importa: WEBP y
# AVIF comparten los primeros 4 bytes con otros contenedores RIFF/ISO-BMFF.
SIGNATURES = [
    (lambda b: b[:3] == b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (lambda b: b[:8] == b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (lambda b: b[:6] in (b"GIF87a", b"GIF89a"), "image/gif", ".gif"),
    (lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP", "image/webp", ".webp"),
    (lambda b: b[4:8] == b"ftyp" and b"avif" in b[8:24], "image/avif", ".avif"),
    (lambda b: b.lstrip()[:5] == b"<?xml" and b"<svg" in b[:512], "image/svg+xml", ".svg"),
    (lambda b: b.lstrip()[:4] == b"<svg", "image/svg+xml", ".svg"),
    (lambda b: b[:2] == b"BM", "image/bmp", ".bmp"),
    (lambda b: b[:4] in (b"II*\x00", b"MM\x00*"), "image/tiff", ".tiff"),
]


def detect(data):
    for test, mime, ext in SIGNATURES:
        try:
            if test(data):
                return mime, ext
        except Exception:
            continue
    return None, None


def main(path):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        blobs = {n: z.read(n) for n in names}
        # zipfile no preserva el orden ni el modo de compresión del mimetype,
        # que en un ePub debe ir primero y sin comprimir. Lo reescribimos a mano.
        infos = {i.filename: i for i in z.infolist()}

    # Candidatos: recursos sin extensión reconocible que además son imágenes.
    renames = {}
    for name, data in blobs.items():
        if name.endswith(".image") or (
            "." not in os.path.basename(name) and data[:1] not in (b"<", b"")
        ):
            mime, ext = detect(data)
            if mime:
                renames[name] = (os.path.splitext(name)[0] + ext, mime)

    if not renames:
        print(0)
        return 0

    def rewrite_refs(text):
        for old, (new, _mime) in renames.items():
            # Las referencias son relativas al archivo que las contiene, así
            # que basta sustituir el nombre base.
            text = text.replace(os.path.basename(old), os.path.basename(new))
        return text

    out = {}
    for name, data in blobs.items():
        target = renames.get(name, (name, None))[0]
        if name.endswith((".opf", ".xhtml", ".html", ".htm", ".ncx", ".css")):
            text = data.decode("utf-8", "replace")
            text = rewrite_refs(text)
            if name.endswith(".opf"):
                # Corregir el media-type de cada item renombrado.
                for old, (new, mime) in renames.items():
                    base = os.path.basename(new)
                    text = re.sub(
                        r'(<item[^>]*href="[^"]*%s"[^>]*media-type=")[^"]*(")'
                        % re.escape(base),
                        r"\g<1>%s\g<2>" % mime,
                        text,
                    )
                # Y el caso en que media-type va antes de href.
                for old, (new, mime) in renames.items():
                    base = os.path.basename(new)
                    text = re.sub(
                        r'(<item[^>]*media-type=")[^"]*("[^>]*href="[^"]*%s")'
                        % re.escape(base),
                        r"\g<1>%s\g<2>" % mime,
                        text,
                    )
            data = text.encode("utf-8")
        out[target] = data

    fd, tmp = tempfile.mkstemp(suffix=".epub", dir=os.path.dirname(os.path.abspath(path)))
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            if "mimetype" in out:
                z.writestr(
                    zipfile.ZipInfo("mimetype"), out.pop("mimetype"), zipfile.ZIP_STORED
                )
            for name, data in out.items():
                src = infos.get(name)
                info = zipfile.ZipInfo(name, date_time=src.date_time if src else (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, data)
        shutil.move(tmp, path)
    except Exception:
        os.path.exists(tmp) and os.unlink(tmp)
        raise

    print(len(renames))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("uso: fix_epub_images.py <archivo.epub>")
    sys.exit(main(sys.argv[1]))
