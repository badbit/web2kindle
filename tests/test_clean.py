"""La limpieza es lo que hace que el Kindle pueda con la tipografía.

Si aquí se cuela un `class`, un `style` o un `div`, el lector deja de mandar
sobre la letra y vuelve el problema que motivó la reescritura.
"""

from web2kindle import clean


def test_solo_sobrevive_la_lista_blanca():
    html = '<div class="x"><span style="color:red">hola</span><p>mundo</p></div>'
    salida = clean.clean(html)
    assert "div" not in salida and "span" not in salida
    assert "hola" in salida and "<p>mundo</p>" in salida


def test_se_van_todos_los_atributos_menos_los_permitidos():
    salida = clean.clean('<p class="c" id="i" data-mw="x">texto</p>')
    assert salida == "<p>texto</p>"


def test_el_enlace_conserva_href_y_nada_mas():
    salida = clean.clean('<a href="https://e.org/a" class="c" target="_blank">a</a>')
    assert salida == '<a href="https://e.org/a">a</a>'


def test_los_scripts_desaparecen_con_su_contenido():
    salida = clean.clean("<p>bien</p><script>malo()</script><style>p{}</style>")
    assert "malo" not in salida and "p{}" not in salida


def test_las_urls_relativas_se_vuelven_absolutas():
    salida = clean.clean('<img src="/f.jpg"><a href="/b">b</a>', base_url="https://e.org/x/y")
    assert 'src="https://e.org/f.jpg"' in salida
    assert 'href="https://e.org/b"' in salida


def test_se_recupera_la_imagen_escondida_en_un_data_attr():
    html = '<img src="data:image/gif;base64,R0lGOD" data-src="https://e.org/real.jpg">'
    assert 'src="https://e.org/real.jpg"' in clean.clean(html)


def test_los_pixeles_de_seguimiento_no_pasan():
    assert "<img" not in clean.clean('<p>t</p><img src="https://e.org/pixel.gif">')
    assert "<img" not in clean.clean('<p>t</p><img src="https://e.org/f.png" width="1" height="1">')


def test_el_enlace_a_un_ancla_se_queda_en_texto():
    assert clean.clean('<p>ver <a href="#nota">nota</a></p>') == "<p>ver nota</p>"


def test_la_llamada_de_nota_al_pie_pierde_el_enlace_pero_no_el_numero():
    html = '<p>dato<a href="https://e.org/a#cite_note-1">[1]</a></p>'
    assert clean.clean(html) == "<p>dato[1]</p>"


def test_el_editar_de_wikipedia_se_va_con_sus_corchetes():
    html = (
        "<h2>Historia</h2>[<p>"
        '<a href="https://es.wikipedia.org/w/index.php?title=X&amp;action=edit&amp;section=1">'
        "editar</a>]</p><p>texto</p>"
    )
    salida = clean.clean(html)
    assert "editar" not in salida
    assert "[" not in salida and "]" not in salida
    assert "<h2>Historia</h2>" in salida and "<p>texto</p>" in salida


def test_el_enlace_rojo_conserva_el_texto():
    """Comparte el `action=edit` con el botón, pero es texto del artículo."""
    html = (
        '<p>crean <a href="https://es.wikipedia.org/wiki/E_Ink?action=edit&amp;redlink=1">'
        "E Ink</a> ya</p>"
    )
    assert clean.clean(html) == "<p>crean E Ink ya</p>"


def test_los_rotulos_de_navegacion_cortos_se_van():
    assert clean.clean("<p>Compartir en Twitter</p><p>Cuerpo</p>") == "<p>Cuerpo</p>"


def test_un_parrafo_largo_que_empieza_igual_se_queda():
    largo = "Lee también las memorias de quien lo vivió, porque " + "x" * 60
    assert largo in clean.clean(f"<p>{largo}</p>")


def test_los_contenedores_vacios_se_recogen():
    assert clean.clean("<ul><li></li><li>  </li></ul><p>t</p>") == "<p>t</p>"


def test_se_quita_el_titular_repetido():
    salida = clean.drop_leading_heading("<h1>Tinta electrónica</h1><p>t</p>", "Tinta electrónica")
    assert salida == "<p>t</p>"


def test_se_quita_aunque_el_titulo_venga_recortado():
    html = "<h1>Tinta electrónica</h1><p>t</p>"
    assert clean.drop_leading_heading(html, "Tinta electrónica - Wikipedia") == "<p>t</p>"


def test_no_se_toca_un_encabezado_distinto():
    html = "<h1>Otra cosa</h1><p>t</p>"
    assert clean.drop_leading_heading(html, "Tinta electrónica") == html


def test_no_se_toca_una_seccion_de_mas_abajo():
    html = "<p>t</p><h2>Historia</h2><p>u</p><h2>Tinta electrónica</h2>"
    assert "<h2>Tinta electrónica</h2>" in clean.drop_leading_heading(html, "Tinta electrónica")


def test_text_of_cuenta_solo_texto():
    assert clean.text_of("<p>uno <strong>dos</strong></p>") == "uno dos"


def test_srcset_aporta_la_imagen_grande():
    html = (
        '<p><img src="https://e.org/pequena.jpg" '
        'srcset="https://e.org/mediana.jpg 400w, https://e.org/grande.jpg 1200w" alt=""/></p>'
    )
    assert "https://e.org/grande.jpg" in clean.clean(html)
