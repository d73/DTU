// Keep launcher liveness independent of history and Jobs rendering.
self.onmessage = ({ data: tab }) => {
    self.onmessage = null;
    const address = new URL('/startup/client', self.location.href);
    address.protocol = self.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const socket = new WebSocket(address.href);
    socket.onopen = () => socket.send(tab);
    socket.onmessage = ({ data }) => {
        if (typeof data === 'string' && data.startsWith('ping:') && socket.readyState === WebSocket.OPEN) {
            socket.send('pong:' + data.slice(5));
        }
    };
    socket.onclose = ({ code }) => self.postMessage(code);
};
