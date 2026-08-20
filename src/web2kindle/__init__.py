"""web2kindle: de una URL a un EPUB legible en el Kindle.

El paquete se divide en piezas que se pueden usar sueltas:

    config   lee ~/.config/web2kindle/config (formato CLAVE=valor)
    extract  descarga la página y saca el artículo (trafilatura)
    browser  renderiza con Chrome por CDP cuando la página es JavaScript
    clean    deja el HTML del artículo en lo mínimo imprescindible
    images   descarga, reescala y recodifica las imágenes
    cover    dibuja la portada tipográfica
    epub     empaqueta el EPUB 3
    send     lo manda por SMTP a la dirección @kindle.com

La CLI (`cli`) y el servidor local (`server`) solo encadenan lo anterior.
"""

__version__ = "2.0.0"
__all__ = ["__version__"]
