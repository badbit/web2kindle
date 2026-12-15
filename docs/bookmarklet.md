# Bookmarklet

Un clic en la barra de marcadores manda la página que estás leyendo al Kindle.
Es la forma más parecida a Push-to-Kindle sin instalar nada en el navegador.

## Instalación

1. Arranca el servidor local (tiene que estar en marcha para que el
   bookmarklet funcione):

   ```bash
   web2kindle-server
   ```

   Para que arranque solo con la sesión, ver «Servicio systemd» más abajo.

2. Genera el bookmarklet con tu puerto y tu token ya sustituidos:

   ```bash
   web2kindle --bookmarklet
   ```

3. Crea un marcador nuevo en el navegador, ponle el nombre que quieras
   («→ Kindle») y pega la línea completa en el campo de la **URL**.

Al pulsarlo aparece un aviso de «Aceptado: convirtiendo y enviando» en cuanto
el servidor acepta la petición. La conversión y el envío siguen en segundo
plano: tardan entre unos segundos y un minuto según la página.

## Variantes

Cambiando `modo` en el cuerpo de la petición se cambia el destino:

| `modo` | Efecto |
|---|---|
| ausente o `send` | ePub al Kindle por correo |
| `local` | AZW3 en `LOCAL_DIR`, sin correo |
| `both` | Envía y además guarda |
| `js` | Fuerza el renderizado con navegador |

Por ejemplo, para un segundo marcador que fuerce el renderizado en sitios que
cargan el texto con JavaScript, añade `,modo:'js'` al objeto JSON.

## Si no funciona

**No pasa nada al pulsar y la consola dice que se bloqueó la petición.**
Algunas páginas con una CSP estricta (`connect-src`) impiden el `fetch` a
localhost. Usa esta variante, que abre una pestaña y la cierra sola; la CSP no
filtra las navegaciones:

```js
javascript:(()=>{const w=window.open('http://127.0.0.1:PUERTO/send?token=TOKEN&url='+encodeURIComponent(location.href));setTimeout(()=>w&&w.close(),1200);})()
```

Sustituye `PUERTO` y `TOKEN` por los valores de tu configuración. La alternativa
sin ninguna limitación de CSP es la extensión de [`../extension/`](../extension/).

**Dice «Error: 401».** El token del bookmarklet no coincide con `SERVER_TOKEN`
del archivo de configuración. Vuelve a generarlo con `--bookmarklet`.

**Dice «Failed to fetch» y el servidor no responde.** El servidor no está en
marcha; compruébalo con `curl -s http://127.0.0.1:8231/health`.

## Servicio systemd

Para que el servidor arranque con la sesión, crea
`~/.config/systemd/user/web2kindle.service`:

```ini
[Unit]
Description=Endpoint local de web2kindle
After=network.target

[Service]
Type=simple
ExecStart=%h/.local/bin/web2kindle-server
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

Y actívalo:

```bash
systemctl --user daemon-reload
systemctl --user enable --now web2kindle
systemctl --user status web2kindle
journalctl --user -u web2kindle -f   # ver los envíos en directo
```
