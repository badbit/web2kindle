# web2kindle

Alternativa local a Push-to-Kindle: convierte una página web en un EPUB pensado
para leerse en tinta electrónica y lo manda al Kindle por correo. Sin límites de
uso y sin que la página pase por servidores de terceros.

Las tres cosas que lo diferencian de mandar el enlace a cualquier servicio:

- **La tipografía la elige el lector.** El EPUB no declara ni familia ni cuerpo
  de letra, así que el menú Aa del Kindle sigue mandando.
- **Portada de verdad**, dibujada con el título, el autor y el medio, en vez de
  una miniatura de la página.
- **Lee las páginas que se montan con JavaScript**, incluso cuando el texto vive
  dentro de un *shadow DOM* —el caso de MSN, por ejemplo, donde Push-to-Kindle
  falla.

## Cómo funciona

```
descarga  →  extracción  →  limpieza  →  imágenes  →  EPUB 3  →  correo
             (3 vías)       (lista       (Pillow)     (zipfile)   (smtplib)
                             blanca)
```

Todo es Python: no hay Node, ni percollate, ni Calibre en el camino normal.
La biblioteca estándar escribe el EPUB (`zipfile`), manda el correo (`smtplib`)
y habla con Chrome (`socket`, protocolo CDP sobre WebSocket).

## Requisitos

- **Python 3.10** o posterior.
- **Chrome o Chromium**, solo para las páginas que necesitan JavaScript.
- `trafilatura`, `Pillow` y `beautifulsoup4`, que instala el propio paquete.
- **Opcional:** `calibre`, únicamente si quieres AZW3 por USB (`--local`).

## Instalación

```bash
git clone https://github.com/badbit/web2kindle
cd web2kindle
./install.sh
```

Instala con `pipx` si está disponible (o con `pip --user`), y crea
`~/.config/web2kindle/config` con permisos `0600` y un token aleatorio.

Comprueba que todo está en su sitio:

```bash
web2kindle --check
```

## Configuración

Edita `~/.config/web2kindle/config`. Los cinco valores obligatorios son
`SMTP_HOST`, `SMTP_USER`, `SMTP_PASS`, `FROM_ADDR` y `KINDLE_ADDR`. El resto
está documentado dentro del propio fichero.

### Los dos pasos en Amazon

En **Gestionar contenido y dispositivos → Preferencias → Configuración de
documentos personales**:

1. Añade tu dirección remitente (`FROM_ADDR`) a la **lista de correos
   electrónicos de documentos personales aprobados**. Si no está, Amazon
   **descarta el correo en silencio**: no hay rebote, no hay aviso y el
   documento no aparece nunca. Es, con diferencia, el fallo más habitual.
2. Copia de la misma pantalla la dirección `@kindle.com` del dispositivo y
   ponla en `KINDLE_ADDR`.

### SMTP de Disroot

```
SMTP_HOST=smtp.disroot.org
SMTP_PORT=465
SMTP_ENC=SSL
```

También funciona el 587 con `SMTP_ENC=TLS` (STARTTLS). Con verificación en dos
pasos (Gmail, Outlook) hace falta una **contraseña de aplicación**, no la de la
cuenta.

## Uso

```bash
web2kindle https://example.com/articulo              # EPUB al Kindle
web2kindle --no-send https://example.com/articulo    # solo generar, para revisar
web2kindle -o /tmp https://example.com/articulo      # guardar donde se diga
web2kindle --local https://example.com/articulo      # AZW3 en LOCAL_DIR (USB)
web2kindle --both https://example.com/articulo       # enviar y guardar
web2kindle --js https://spa.example.com/articulo     # forzar el navegador
web2kindle --no-cover https://example.com/articulo   # sin portada generada
web2kindle -t 'Mi título' -a 'Autora' <url>          # metadatos a mano
web2kindle url1 url2 url3                            # un solo EPUB con índice
web2kindle --individual url1 url2                    # un archivo por URL
web2kindle ~/notas/articulo.md                       # fichero Markdown local
web2kindle ~/Descargas/pagina.html                  # página HTML guardada
web2kindle https://e.org/a ~/notas/b.md              # mezcla de URL y fichero
web2kindle ~/libros/libro.epub                      # EPUB tal cual, sin reconstruir
```

Un `.epub` se valida y se entrega **tal cual** (el título y el autor se leen
de su `content.opf` para el asunto), así conserva portada, índice y fuentes;
por eso ha de ser la única entrada de la invocación.

### Ficheros locales

Además de URLs, cualquier argumento puede ser la ruta de un fichero
`.md`/`.markdown`, `.html`/`.htm`, `.txt` o `.epub` de tu disco. Se convierte con el
mismo pipeline (limpieza, portada, EPUB, correo o `--local`), así que no hay
que abrir un conversor aparte. Las imágenes relativas (`![foto](img.jpg)` o
`<img src="img.jpg">`) se buscan junto al fichero y se incrustan; un enlace
`file:` se deja como texto, porque en el EPUB no llevaría a ninguna parte.

Del Markdown se respeta una cabecera inicial opcional:

```markdown
---
title: Mi nota
author: Yo
date: 2026-01-02
---
# Título si no hay `title` arriba
```

Sin cabecera, el título sale del primer encabezado o del nombre del fichero.
El servidor local y la extensión siguen aceptando solo URLs: los ficheros se
envían desde la CLI.

`--help` lista todas las opciones.

> Si vienes de la versión 1.0 en bash: las opciones son las mismas salvo
> `--cover`, que ha cambiado de sentido. Ahora la portada se genera siempre y lo
> que hay es `--no-cover` para quitarla.

### Desde el navegador

- **Bookmarklet** (un clic, sin instalar nada): ver
  [`docs/bookmarklet.md`](docs/bookmarklet.md).
- **Extensión** (sin las limitaciones de CSP del bookmarklet, con menú
  contextual sobre enlaces): ver [`extension/`](extension/).

Ambos necesitan el servidor local en marcha:

```bash
web2kindle-server
```

En `docs/bookmarklet.md` está la unidad systemd para que arranque con la sesión.

## La extensión

Se carga sin empaquetar; no hace falta publicarla en ninguna tienda.

**Chrome / Chromium / Brave:** `chrome://extensions` → activa «Modo de
desarrollador» → «Cargar descomprimida» → elige la carpeta `extension/`.

**Firefox:** `about:debugging#/runtime/this-firefox` → «Cargar complemento
temporal» → elige `extension/manifest.json`. Firefox la descarga al cerrar, hay
que volver a cargarla en cada sesión.

Después abre las opciones de la extensión y pega el token
(`grep SERVER_TOKEN ~/.config/web2kindle/config`). El botón «Probar conexión»
confirma que el servidor responde.

Qué ofrece: clic en el icono para enviar la pestaña actual, y menú contextual
con «Enviar este enlace al Kindle» (sin abrirlo), «Enviar esta página» y
«Enviar esta página renderizando JavaScript».

## Por qué el Kindle deja cambiar la letra

Es el motivo por el que existe la versión 2.0. En cuanto un EPUB declara
`font-family` o `font-size` en el cuerpo, el Kindle lo interpreta como «fuente
del editor», bloquea el menú Aa y hay que ir a desactivarla a mano en cada
documento. La hoja de estilo de `assets/kindle.css` define **estructura y nada
más**: márgenes, interlineado, huérfanas y viudas, tablas y bloques de código.
Ni familia, ni cuerpo, ni `text-align`, ni `@font-face`, ni medidas en píxeles.

Lo que lo hace posible es la limpieza. En vez de ir tachando lo que molesta —una
lista negra que siempre se queda corta— se conserva **solo** lo que está en una
lista blanca de etiquetas, y se tira el resto conservando el texto. Al EPUB
llegan siempre las mismas veinte etiquetas, sin un solo `class`, `style` ni
`div`. Con un marcado así, cuatro reglas de CSS bastan.

Si prefieres el texto justificado, `JUSTIFY=1` añade la regla. Y `CSS_FILE`
sustituye la hoja entera por la tuya.

## La portada

Se dibuja con Pillow: papel crema, tinta casi negra, dos filetes y el título
ajustado al hueco. Nada de degradados ni color, que en tinta electrónica salen
gris sucio. Lleva el medio arriba, el título y el autor en el centro, y la fecha
de publicación abajo.

Si la página no declara fecha, **no se pone ninguna**: la de hoy se leería como
la fecha del artículo y sería mentira.

## Cómo decide si hace falta el navegador

Se prueban tres vías y **se queda con la que más texto dé**, porque el
renderizado no siempre mejora las cosas:

1. **Estática.** Descarga y extracción directa. Es la rápida.
2. **JSON-LD.** Muchos sitios publican el artículo entero en el `articleBody`
   del `<script type="application/ld+json">` que ponen para Google.
3. **Navegador.** Solo si las anteriores no llegan a `MIN_CHARS` (1500).

La tercera vía no usa `--dump-dom`, que sería lo obvio, porque **no serializa el
shadow DOM**: en MSN devuelve 116 caracteres de texto visible. En su lugar se
levanta Chrome con `--remote-debugging-port` y se habla CDP por un WebSocket
escrito a mano (unas setenta líneas de `socket` y `struct`, para no meter una
dependencia por esto). Eso permite inyectar JavaScript que copia el contenido de
cada shadow root dentro del documento —procesando los anfitriones **de dentro
hacia fuera**, o los anidados se pierden— y esperar a que el texto deje de
crecer. En el mismo artículo de MSN se pasa de 116 a 28.742 caracteres de DOM,
de los que trafilatura saca 14.146 de artículo.

Antes de eso hay un paso de scroll por pantallas, que es lo que dispara la carga
diferida de las imágenes.

Si tras los tres intentos hay menos de `ABORT_CHARS` (200) caracteres, se aborta
con error en lugar de mandar un EPUB vacío al Kindle.

`--js` va directo al navegador; `--no-js` lo prohíbe.

## Registro

Cada operación deja una línea en `~/.local/state/web2kindle/log`:

```bash
tail ~/.local/state/web2kindle/log
```

Merece la pena mirarlo cuando algo no aparece en el Kindle, porque los fallos
del lado de Amazon son silenciosos. El servidor local además expone un resumen
en `http://127.0.0.1:8231/health` (sin token solo confirma que está vivo; con
`?token=…` o la cabecera `X-Web2kindle-Token` incluye el último trabajo) y el
estado de cada envío aceptado en `/status?id=…&token=…` — el `202` de `/send`
solo significa «aceptado», la conversión sigue en segundo plano.

## Limitaciones conocidas

- **Muros de pago.** Se extrae lo que el servidor entrega. Si el artículo está
  tras un muro real, llega el fragmento visible.
- **PDF servido en la URL.** No se procesa; el comando falla con un mensaje.
  Para eso, manda el PDF directamente por correo a tu `@kindle.com`.
- **Sitios que exigen sesión.** El navegador arranca con un perfil limpio, sin
  cookies, así que lo que dependa de estar identificado no se ve.
- **50 MB por correo.** Es el tope de Amazon. Un artículo con muchas fotos puede
  acercarse; `IMAGE_MAX_WIDTH` más bajo o `EMBED_IMAGES=0` lo resuelven.
- **Un Kindle por configuración.** `KINDLE_ADDR` es una sola dirección.
- **Direcciones privadas.** Por defecto no se descarga nada de IPs
  privadas/reservadas ni de `localhost` (para que una URL pública no pueda
  redirigir a tu LAN). Si lees páginas de tu red local, pon
  `ALLOW_PRIVATE_URLS=1`.

## Desarrollo

```bash
pip install -e '.[dev]'
pytest -q
ruff check src tests
```

Los tests no tocan la red: las imágenes se generan con Pillow y el SMTP es de
mentira.

| Módulo | Qué hace |
|---|---|
| `config.py` | Lee `CLAVE=valor` sin ejecutar nada |
| `extract.py` | Las tres vías de extracción y los metadatos |
| `browser.py` | Chrome por CDP, con el WebSocket a mano y el shadow DOM |
| `clean.py` | La lista blanca de etiquetas |
| `images.py` | Descarga, reescala y recodifica las imágenes |
| `cover.py` | Dibuja la portada |
| `epub.py` | Escribe el EPUB 3 con `zipfile` |
| `send.py` | El correo, con los errores traducidos a algo accionable |
| `pipeline.py` | Encadena todo lo anterior |
| `cli.py` | La línea de órdenes |
| `server.py` | El endpoint local para el bookmarklet y la extensión |

## Licencia

[AGPL-3.0-or-later](LICENSE). Es libre según la FSF y la OSI, y está en la lista
de licencias aceptadas por Debian.
