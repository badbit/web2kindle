const $ = (id) => document.getElementById(id);

function estado(texto, clase) {
	const el = $('estado');
	el.textContent = texto;
	el.className = clase || '';
}

chrome.storage.local.get({ port: 8231, token: '' }).then((cfg) => {
	$('port').value = cfg.port;
	$('token').value = cfg.token;
});

$('guardar').addEventListener('click', async () => {
	const port = parseInt($('port').value, 10);
	if (!Number.isInteger(port) || port < 1 || port > 65535) {
		estado('Puerto inválido.', 'mal');
		return;
	}
	await chrome.storage.local.set({ port, token: $('token').value.trim() });
	estado('Guardado.', 'ok');
});

$('probar').addEventListener('click', async () => {
	const port = parseInt($('port').value, 10) || 8231;
	estado('Comprobando…');
	try {
		const res = await fetch(`http://127.0.0.1:${port}/health`);
		const data = await res.json();
		estado(
			`Servidor activo. Envíos correctos: ${data.ok}, con error: ${data.error}.`,
			'ok'
		);
	} catch {
		estado(`No responde en 127.0.0.1:${port}. ¿Está arrancado web2kindle-server?`, 'mal');
	}
});
