"""CLI: combinaciones, --both parcial y rutas de configuración."""

from types import SimpleNamespace

from web2kindle import cli
from web2kindle.config import Config


def _args(**cambios):
    base = dict(
        urls=["https://e.org/a"], local=False, both=False, no_send=False,
        output=None, bundle=False, individual=False, js=False, no_js=False,
        title="", author="", cover=None,
    )
    base.update(cambios)
    return SimpleNamespace(**base)


def test_combinaciones_contradictorias():
    assert "excluyentes" in cli._error_combinaciones(_args(local=True, both=True))
    assert "excluyentes" in cli._error_combinaciones(_args(local=True, output="/tmp/x"))
    assert "contradicen" in cli._error_combinaciones(_args(bundle=True, individual=True))
    assert "--individual" in cli._error_combinaciones(
        _args(individual=True, urls=["https://e.org/a", "https://e.org/b"], title="T")
    )
    assert cli._error_combinaciones(_args(no_send=True, output="/tmp/x")) == ""
    assert cli._error_combinaciones(_args()) == ""
    assert "--js" in cli._error_combinaciones(_args(js=True, urls=["nota.md"]))
    assert "tal cual" in cli._error_combinaciones(
        _args(urls=["libro.epub", "https://e.org/a"])
    )


def test_main_convierte_un_markdown_local(tmp_path):
    import zipfile
    from io import BytesIO

    cfg = tmp_path / "config"
    cfg.write_text("SMTP_HOST=smtp.e.org\n", encoding="utf-8")
    nota = tmp_path / "mi-nota.md"
    nota.write_text("# Nota local\n\nHola desde un fichero. " * 5, encoding="utf-8")
    salida = tmp_path / "salida"
    salida.mkdir()
    assert cli.main([
        "--config", str(cfg), "--no-send", "-o", str(salida), str(nota),
    ]) == 0
    epubs = list(salida.glob("*.epub"))
    assert len(epubs) == 1
    zf = zipfile.ZipFile(BytesIO(epubs[0].read_bytes()))
    pagina = zf.read("OEBPS/art-001.xhtml").decode()
    assert "Hola desde un fichero" in pagina


def test_both_con_fallo_de_azw3_es_parcial_no_total(monkeypatch, capsys):
    libro = SimpleNamespace(title="T")
    hechos = []
    monkeypatch.setattr(cli, "build", lambda *a, **k: libro)
    monkeypatch.setattr(cli, "deliver_email",
                        lambda *a, **k: hechos.append("correo"))
    monkeypatch.setattr(cli, "log", lambda *a: None)

    def azw3_falla(*a, **k):
        raise RuntimeError("calibre roto")

    monkeypatch.setattr(cli, "save_azw3", azw3_falla)
    resultado = cli.procesar(
        ["https://e.org/a"], Config(kindle_addr="x@kindle.com", from_addr="a@b.c"),
        _args(), "both",
    )
    assert hechos == ["correo"]
    assert resultado == 1                      # parcial: avisar, sin decir "no enviado"
    assert "ya se envió" in capsys.readouterr().err


def test_bookmarklet_escapa_el_token(monkeypatch, capsys):
    cfg = Config(server_token="a'b\\c", server_port=8231)
    assert cli.bookmarklet(cfg) == 0
    salida = capsys.readouterr().out
    assert '"a\'b\\\\c"' in salida or "\\u" in salida or "a'b" in salida
    assert "token:'a'b" not in salida


def test_check_usa_la_ruta_pasada(tmp_path, capsys):
    ruta = tmp_path / "mi-config"
    ruta.write_text("SMTP_HOST=h\n")
    ruta.chmod(0o600)
    cli.check(Config(smtp_host="h"), ruta)
    assert str(ruta) in capsys.readouterr().out


def test_main_envia_un_epub_tal_cual(tmp_path):
    import zipfile

    cfg = tmp_path / "config"
    cfg.write_text("SMTP_HOST=smtp.e.org\n", encoding="utf-8")
    libro = tmp_path / "mi libro.epub"
    with zipfile.ZipFile(libro, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip",
                    compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="content.opf"/></rootfiles></container>',
        )
        zf.writestr(
            "content.opf",
            '<package xmlns="http://www.idpf.org/2007/opf">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>Mi libro</dc:title></metadata></package>",
        )
    salida = tmp_path / "salida"
    salida.mkdir()
    assert cli.main([
        "--config", str(cfg), "--no-send", "-o", str(salida), str(libro),
    ]) == 0
    copiado = salida / "mi libro.epub"
    assert copiado.exists()
    assert copiado.read_bytes() == libro.read_bytes()


def test_unique_path_no_sobrescribe(tmp_path):
    primero = tmp_path / "articulo.epub"
    primero.write_bytes(b"1")
    segundo = cli._unique_path(primero)
    assert segundo != primero and segundo.name == "articulo-2.epub"
