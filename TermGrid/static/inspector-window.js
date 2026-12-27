const bridge = window.chrome.webview;
const frame = document.querySelector('iframe');
const pick = document.querySelector('button');
const handle = document.querySelector('strong');
const send = (command, query) => bridge.postMessage({command, query});
let query = '';
inspectorDrag(handle, () => send('drop'), send);
pick.onclick = () => send('pick');
bridge.addEventListener('message', ({data}) => {
  if (data.inspector === 'show') {
    query = data.query;
    frame.src = '/inspector/?' + query;
  } else {
    pick.setAttribute('aria-pressed', data.inspector === 'started');
  }
});
window.addEventListener('message', event => {
  if (event.origin !== location.origin || event.source !== frame.contentWindow) return;
  if (event.data?.type === 'dtu-close') send('close');
  if (event.data?.type === 'dtu-selection') {
    const params = new URLSearchParams(query);
    params.set('ref', event.data.ref);
    send('selection', params.toString());
  }
});
send('ready');
