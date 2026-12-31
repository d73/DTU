(() => {
    let worker, socket, retry;
    function stop() {
        clearTimeout(retry);
        worker?.terminate();
        worker = undefined;
        socket?.close(1000);
        socket = undefined;
    }

    function closed(code) {
        stop();
        if (code === 1008) sessionStorage.removeItem('aichat-launcher-tab');
        else if (code !== 1000) retry = setTimeout(connect, 1000);
    }

    // Keep the lease working if a policy or network failure blocks workers.
    function fallback(tab) {
        stop();
        let client;
        try {
            const address = new URL('/startup/client', location.href);
            address.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
            client = new WebSocket(address.href);
        } catch {
            // Use the same reconnect path as an abnormal socket close.
            closed(1006);
            return;
        }
        socket = client;
        client.onopen = () => client.send(tab);
        client.onmessage = ({ data }) => {
            if (typeof data === 'string' && data.startsWith('ping:') && client.readyState === WebSocket.OPEN) {
                client.send('pong:' + data.slice(5));
            }
        };
        client.onclose = ({ code }) => {
            if (socket === client) closed(code);
        };
    }

    function connect() {
        const tab = sessionStorage.getItem('aichat-launcher-tab');
        if (!tab || worker || socket) return;
        try {
            const current = new Worker('/static/startup-client.js?v=2');
            worker = current;
            current.onerror = current.onmessageerror = () => {
                if (worker === current) fallback(tab);
            };
            current.onmessage = ({ data }) => {
                if (worker === current) closed(data);
            };
            current.postMessage(tab);
        } catch {
            fallback(tab);
        }
    }

    addEventListener('pagehide', stop);
    addEventListener('pageshow', event => { if (event.persisted) connect(); });
    connect();
})();
