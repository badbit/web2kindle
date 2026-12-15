// Envoltorio sobre el endpoint local de web2kindle. A diferencia del
// bookmarklet, las peticiones salen del contexto de la extensión, así que la
// CSP de la página no las bloquea nunca.

const DEFAULTS = { port: 8231, token: '' };

async function config() {
	const cfg = await chrome.storage.local.get(DEFAULTS);
	return { port: cfg.port || DEFAULTS.port, token: cfg.token || '' };
}

function notify(title, message) {
	// Sin icono la notificación falla en Chrome, así que se usa un PNG de 1x1
	// transparente incrustado: la extensión no necesita recursos externos.
	chrome.notifications.create({
		type: 'basic',
		iconUrl:
			'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVR42mNkAAIAAAoAAv/lxKUAAAAASUVORK5CYII=',
		title,
		message
	});
}

async function send(url, modo) {
	const { port, token } = await config();

	if (!token) {
		notify('web2kindle', 'Falta el token: configúralo en las opciones de la extensión.');
		chrome.runtime.openOptionsPage();
		return;
	}
	if (!/^https?:\/\//.test(url)) {
		notify('web2kindle', 'Esta página no se puede enviar (no es http ni https).');
		return;
	}

	try {
		const res = await fetch(`http://127.0.0.1:${port}/send`, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ url, token, modo })
		});

		if (res.ok) {
			// 202 = aceptado; la conversión y el correo siguen en el servidor.
			notify('Aceptado en web2kindle', shorten(url));
		} else {
			const detail = await res.text().catch(() => '');
			const msg =
				res.status === 401
					? 'Token inválido: revisa las opciones de la extensión.'
					: `El servidor respondió ${res.status}. ${detail}`;
			notify('web2kindle: error', msg);
		}
	} catch (err) {
		notify(
			'web2kindle: sin conexión',
			`No se pudo contactar con 127.0.0.1:${port}. ¿Está arrancado web2kindle-server?`
		);
	}
}

function shorten(url) {
	try {
		const u = new URL(url);
		return u.hostname.replace(/^www\./, '') + u.pathname.slice(0, 60);
	} catch {
		return url;
	}
}

// Clic en el icono de la barra: envía la pestaña activa.
chrome.action.onClicked.addListener((tab) => {
	if (tab?.url) send(tab.url, 'send');
});

// Menú contextual: sobre un enlace envía el destino sin abrirlo; sobre la
// página, la página misma. La variante con renderizado va aparte porque es
// bastante más lenta y solo hace falta en algunos sitios.
chrome.runtime.onInstalled.addListener(() => {
	chrome.contextMenus.create({
		id: 'w2k-link',
		title: 'Enviar este enlace al Kindle',
		contexts: ['link']
	});
	chrome.contextMenus.create({
		id: 'w2k-page',
		title: 'Enviar esta página al Kindle',
		contexts: ['page']
	});
	chrome.contextMenus.create({
		id: 'w2k-page-js',
		title: 'Enviar esta página al Kindle (renderizando JavaScript)',
		contexts: ['page']
	});
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
	switch (info.menuItemId) {
		case 'w2k-link':
			send(info.linkUrl, 'send');
			break;
		case 'w2k-page':
			send(info.pageUrl || tab?.url, 'send');
			break;
		case 'w2k-page-js':
			send(info.pageUrl || tab?.url, 'js');
			break;
	}
});
