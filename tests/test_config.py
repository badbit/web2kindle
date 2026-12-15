"""El fichero de configuración se lee, nunca se ejecuta."""

import pytest

from web2kindle.config import Config, ConfigError, parse_env_file


def escribir(tmp_path, texto):
    ruta = tmp_path / "config"
    ruta.write_text(texto, encoding="utf-8")
    return ruta


def test_clave_valor_con_comentarios(tmp_path):
    ruta = escribir(tmp_path, "# comentario\nSMTP_HOST=smtp.disroot.org\n\nSMTP_PORT=587\n")
    assert parse_env_file(ruta) == {"SMTP_HOST": "smtp.disroot.org", "SMTP_PORT": "587"}


def test_se_quitan_las_comillas_como_lo_haria_el_shell(tmp_path):
    ruta = escribir(tmp_path, "SMTP_PASS='con espacio'\nFROM_ADDR=\"a@b.org\"\n")
    datos = parse_env_file(ruta)
    assert datos["SMTP_PASS"] == "con espacio"
    assert datos["FROM_ADDR"] == "a@b.org"


def test_no_se_ejecuta_nada(tmp_path):
    """Antes el fichero se cargaba con `source`; ahora `$(...)` es texto."""
    ruta = escribir(tmp_path, "SMTP_PASS=$(touch /tmp/w2k-no-debe-existir)\n")
    valor = parse_env_file(ruta)["SMTP_PASS"]
    assert "touch" in valor
    assert not (tmp_path.parent / "w2k-no-debe-existir").exists()


def test_los_tipos_se_convierten(tmp_path):
    ruta = escribir(tmp_path, "SMTP_PORT=587\nTIMEOUT=12.5\nCOVER=0\nJUSTIFY=si\n")
    cfg = Config.load(ruta)
    assert cfg.smtp_port == 587
    assert cfg.timeout == 12.5
    assert cfg.make_cover is False
    assert cfg.justify is True


def test_un_valor_ilegible_no_tumba_la_carga(tmp_path):
    cfg = Config.load(escribir(tmp_path, "SMTP_PORT=cuarenta\n"))
    assert cfg.smtp_port == 465            # el de serie


def test_smtp_enc_en_mayusculas(tmp_path):
    assert Config.load(escribir(tmp_path, "SMTP_ENC=tls\n")).smtp_enc == "TLS"


def test_los_valores_de_la_plantilla_cuentan_como_ausentes():
    cfg = Config(
        smtp_host="smtp.disroot.org",
        smtp_user="tu_usuario@disroot.org",
        smtp_pass="tu_contraseña",
        from_addr="",
        kindle_addr="tu_kindle@kindle.com",
    )
    with pytest.raises(ConfigError) as error:
        cfg.require_send()
    for clave in ("SMTP_USER", "SMTP_PASS", "FROM_ADDR", "KINDLE_ADDR"):
        assert clave in str(error.value)
    assert "SMTP_HOST" not in str(error.value)


def test_configuracion_completa_no_se_queja():
    Config(
        smtp_host="smtp.disroot.org",
        smtp_user="yo@disroot.org",
        smtp_pass="secreto",
        from_addr="yo@disroot.org",
        kindle_addr="yo@kindle.com",
    ).require_send()


def test_aviso_si_el_destino_no_es_un_kindle():
    assert Config(kindle_addr="yo@gmail.com").kindle_warning
    assert not Config(kindle_addr="yo@kindle.com").kindle_warning


def test_sin_fichero_valen_los_valores_de_serie(tmp_path):
    cfg = Config.load(tmp_path / "no-existe")
    assert cfg.server_port == 8231 and cfg.make_cover is True


def test_sin_fichero_pero_obligatorio_falla(tmp_path):
    with pytest.raises(ConfigError):
        Config.load(tmp_path / "no-existe", required=True)


def test_la_plantilla_trae_todas_las_claves_que_se_leen():
    """Si se añade una opción y no se documenta, nadie se entera de que existe."""
    from importlib import resources

    plantilla = resources.files("web2kindle.assets").joinpath("config.example").read_text("utf-8")
    for clave in ("SMTP_HOST", "SMTP_PORT", "SMTP_ENC", "SMTP_USER", "SMTP_PASS", "FROM_ADDR",
                  "KINDLE_ADDR", "LOCAL_DIR", "OUTPUT_PROFILE", "SERVER_PORT", "SERVER_TOKEN",
                  "CHROME_BIN", "MIN_CHARS", "ABORT_CHARS", "TIMEOUT", "BROWSER_BUDGET",
                  "USER_AGENT", "LANGUAGE", "EMBED_IMAGES", "IMAGE_MAX_WIDTH", "IMAGE_GRAYSCALE",
                  "COVER", "JUSTIFY", "CSS_FILE", "ALLOW_PRIVATE_URLS"):
        assert f"{clave}=" in plantilla, clave


def test_valores_sin_comillas_no_se_truncan(tmp_path, monkeypatch):
    """Antes solo sobrevivía el primer token: un secreto con espacios o `#`
    quedaba mutilado en silencio."""
    ruta = escribir(tmp_path, "SMTP_PASS=mi secreto largo\nTOKEN=abc#def\n")
    datos = parse_env_file(ruta)
    assert datos["SMTP_PASS"] == "mi secreto largo"
    assert datos["TOKEN"] == "abc#def"
    ruta = escribir(tmp_path, "TOKEN=abc # una nota\n")
    assert parse_env_file(ruta)["TOKEN"] == "abc"


def test_expandvars_solo_en_rutas_no_en_secretos(tmp_path, monkeypatch):
    monkeypatch.setenv("W2K_CASA", "/tmp/casa")
    ruta = escribir(tmp_path, 'SMTP_PASS=pa$W2K_CASA$$x\nLOCAL_DIR=$W2K_CASA/salida\n')
    datos = parse_env_file(ruta)
    assert datos["SMTP_PASS"] == "pa$W2K_CASA$$x"
    assert datos["LOCAL_DIR"] == "/tmp/casa/salida"


def test_smtp_enc_invalido_se_rechaza_y_starttls_es_alias(tmp_path):
    with pytest.raises(ConfigError):
        Config.load(escribir(tmp_path, "SMTP_ENC=STARTTLS2\n"))
    assert Config.load(escribir(tmp_path, "SMTP_ENC=starttls\n")).smtp_enc == "TLS"


def test_allow_private_urls(tmp_path):
    cfg = Config.load(escribir(tmp_path, "ALLOW_PRIVATE_URLS=1\n"))
    assert cfg.allow_private_urls is True
