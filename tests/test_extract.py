"""Metadatos: título sin el nombre del medio pegado y fecha que no mienta."""

from datetime import date

import pytest

from web2kindle.extract import Article, _declared_date, _parse_date, _strip_site_suffix, domain_of


@pytest.mark.parametrize(
    ("titulo", "sitio", "dominio", "esperado"),
    [
        # El `<title>` y la ficha del sitio casi nunca dicen lo mismo.
        ("Tinta electrónica - Wikipedia, la enciclopedia libre", "Wikipedia",
         "es.wikipedia.org", "Tinta electrónica"),
        ("Cómo funciona el papel electrónico | Xataka", "", "www.xataka.com",
         "Cómo funciona el papel electrónico"),
        ("Un titular cualquiera · El Diario", "elDiario.es", "www.eldiario.es",
         "Un titular cualquiera"),
        # Y aquí el guion es del titular: recortarlo sería destrozarlo.
        ("Bell Labs - una historia de la innovación", "El País", "elpais.com",
         "Bell Labs - una historia de la innovación"),
        ("Algo muy interesante - Especial de verano", "", "es.example.com",
         "Algo muy interesante - Especial de verano"),
        # Sin cola que quitar.
        ("What the legendary Bell Labs can teach us", "MSN", "www.msn.com",
         "What the legendary Bell Labs can teach us"),
    ],
)
def test_cola_del_medio(titulo, sitio, dominio, esperado):
    assert _strip_site_suffix(titulo, sitio, dominio) == esperado


def test_no_deja_el_titulo_en_nada():
    corto = "Hola - Wikipedia"
    assert _strip_site_suffix(corto, "Wikipedia", "wikipedia.org") == corto


def test_fecha_iso():
    assert _parse_date("2005-10-28T12:00:00Z") == "2005-10-28"


def test_fecha_en_marca_de_tiempo_unix():
    """MSN publica `article:published_time` en segundos; htmldate no lo entiende."""
    assert _parse_date("1774713600") == "2026-03-28"
    assert _parse_date("1774713600000") == "2026-03-28"


def test_numeros_que_no_son_fechas():
    assert _parse_date("42") == ""
    assert _parse_date("99999999999999") == ""
    assert _parse_date("ayer") == ""


def test_fecha_declarada_en_la_pagina():
    pagina = '<meta property="article:published_time" content="1774713600">'
    assert _declared_date(pagina) == "2026-03-28"
    json_ld = '<script>{"datePublished": "2020-01-02T00:00:00"}</script>'
    assert _declared_date(json_ld) == "2020-01-02"
    assert _declared_date("<p>nada</p>") == ""


def test_sin_fecha_no_se_inventa_ninguna():
    """Poner la de hoy la haría pasar por fecha de publicación."""
    assert Article(url="https://e.org/a").display_date() == ""
    con_fecha = Article(url="https://e.org/a", date="2005-10-28")
    assert con_fecha.display_date() == "28 de octubre de 2005"


def test_el_autor_cae_al_sitio_y_luego_al_dominio():
    assert Article(url="https://e.org/a", site="El Medio").display_author() == "El Medio"
    assert Article(url="https://e.org/a").display_author() == "e.org"


def test_dominio():
    assert domain_of("https://www.example.org/a/b?c=1") == "example.org"


def test_fecha_de_hoy_no_se_toma_por_buena_si_la_pagina_declara_otra():
    hoy = date.today().isoformat()
    assert _parse_date(hoy) == hoy
