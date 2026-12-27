(() => {
  const modal = document.createElement('dialog');
  modal.className = 'inspect-dialog';
  modal.setAttribute('aria-label', 'Inspector');
  modal.innerHTML = '<button type="button" aria-label="Close Inspector">×</button><iframe title="Inspector"></iframe>';
  document.body.append(modal);
  const frame = modal.querySelector('iframe');
  modal.querySelector('button').onclick = () => modal.close();
  modal.onclose = () => frame.removeAttribute('src');
  window.addEventListener('message', event => {
    if (modal.open && event.source === frame.contentWindow && event.origin === location.origin &&
        event.data?.type === 'dtu-selection') {
      const params = new URLSearchParams(selection);
      params.set('ref', event.data.ref);
      selection = params.toString();
    }
    if (modal.open && event.origin === location.origin && event.source === frame.contentWindow &&
        event.data?.type === 'dtu-close') modal.close();
  });

  const bar = document.createElement('div');
  bar.className = 'inspect-bar';
  const menu = document.createElement('div');
  menu.className = 'inspect-menu';
  let toggle, marked, away = false, selection = '';
  const bridge = window.chrome?.webview;
  function send(command, query = '') {
    bridge.postMessage({ action: 'inspector', target: 'inspector', command, query });
  }
  const handle = document.querySelector('.topbar [data-inspect-open]');
  if (bridge && handle) {
    bridge.addEventListener('message', ({ data }) => {
      if (data.inspectorAvailable) {
        away = data.inspectorAway;
        document.body.classList.toggle('inspect-away', away);
        if (away && modal.open) modal.close();
        if (!handle.onpointerdown) {
          const title = document.createElement('strong');
          title.textContent = 'Inspector';
          modal.prepend(title);
          inspectorDrag(title, event => {
            const rect = modal.getBoundingClientRect();
            if (event.clientX < rect.left || event.clientX > rect.right ||
                event.clientY < rect.top || event.clientY > rect.bottom) send('tear', selection);
          });
        }
        if (!handle.onpointerdown) inspectorDrag(handle, event => {
          const bounds = handle.closest('.topbar').getBoundingClientRect();
          if (event.clientY < 0 || event.clientY > bounds.bottom || event.clientX < 0 || event.clientX > innerWidth)
            send('tear', selection);
        });
      }
      if (data.inspector === 'pick') {
        const button = document.querySelector('dialog[open] [data-inspect-pick], .topbar [data-inspect-pick]');
        button?.click();
      }
      if (data.inspector === 'preview') {
        const bounds = handle.closest('.topbar').getBoundingClientRect();
        const x = data.x / devicePixelRatio, y = data.y / devicePixelRatio;
        const over = x >= bounds.left && x <= bounds.right && y >= bounds.top && y <= bounds.bottom;
        document.body.classList.toggle('inspect-drop', over && data.phase === 'drag');
        if (over && data.phase === 'drop') send('dock');
      }
      if (data.inspector === 'dock') {
        stop();
        document.body.classList.remove('inspect-drop');
        selection = data.query;
      }
    });
  }

  function highlight(node) {
    marked?.classList.remove('inspect-highlight');
    marked = node;
    marked?.classList.add('inspect-highlight');
  }

  function stop() {
    if (toggle && away) send('stop');
    toggle?.setAttribute('aria-pressed', 'false');
    toggle = null;
    highlight(null);
    menu.remove();
    bar.remove();
  }

  function open(kind, id, directory = false, team = "") {
    stop();
    const params = new URLSearchParams();
    if (kind) { params.set('kind', kind); params.set('id', id); }
    if (directory) params.set('directory', '1');
    if (team) params.set('team', team);
    if (kind || directory) selection = params.toString();
    if (away) return send('show', selection);
    frame.src = '/inspector/?' + selection;
    modal.showModal();
    frame.focus();
  }

  function targets(node) {
    const result = [];
    function add(element, kind, id) {
      if (id) result.push({ element, kind, id });
    }
    const wizard = node.closest('.team-wizard');
    if (wizard) {
      const card = node.closest('[data-inspect-kind]');
      const row = node.closest('tr[data-row]');
      if (card) add(card, card.dataset.inspectKind, card.dataset.inspectId);
      if (row) add(row, 'Member', row.querySelector('[data-field="name"]')?.value);
      const team = node.closest('[data-inspect-team]');
      add(team, 'Team', team?.dataset.inspectTeam);
    } else {
      const pane = node.closest('.tile[data-pane]');
      add(pane, 'Pane', pane?.dataset.pane);
      const tab = node.closest('[data-inspect-workspace]') ||
        (pane && document.querySelector('[data-inspect-workspace][aria-selected="true"]'));
      add(tab, 'Workspace', tab?.dataset.inspectWorkspace);
    }
    return result;
  }

  function consume(event) {
    event.preventDefault();
    event.stopImmediatePropagation();
  }

  window.addEventListener('click', event => {
    const button = event.target.closest('[data-inspect-open],[data-inspect-pick]');
    if (!button) {
      if (!away || !toggle || menu.contains(event.target)) return;
      const target = targets(event.target)[0];
      if (!target) return;
      consume(event);
      const wizard = event.target.closest('.team-wizard');
      return open(target.kind, target.id, !!wizard, wizard?.dataset.inspectTeam);
    }
    consume(event);
    if (button.hasAttribute('data-inspect-open')) return open(null, null, !!button.closest('.team-wizard'));
    if (toggle) return stop();
    toggle = button;
    if (away) send('started');
    toggle.setAttribute('aria-pressed', 'true');
    bar.textContent = away ? 'Click to inspect · Right-click for options · Esc to exit' : 'Inspection Mode · Right-click an object · Esc to exit';
    (button.closest('dialog') || document.body).append(bar);
  }, true);

  window.addEventListener('pointermove', event => {
    if (toggle && !menu.isConnected) highlight(targets(event.target)[0]?.element);
  }, true);
  window.addEventListener('keydown', event => {
    if (toggle && event.key === 'Escape') {
      consume(event);
      stop();
    }
  }, true);
  document.addEventListener('close', event => {
    if (toggle && event.target.contains(toggle)) stop();
  }, true);

  for (const type of ['pointerdown', 'mousedown', 'mouseup', 'contextmenu']) {
    window.addEventListener(type, event => {
      if (!toggle) return;
      if (!toggle.isConnected) return stop();
      if (type === 'pointerdown' && !menu.contains(event.target)) menu.remove();
      if (type !== 'contextmenu' && event.button !== 2) return;
      const choices = targets(event.target);
      if (!choices.length) return;
      consume(event);
      if (type !== 'contextmenu') return;
      menu.replaceChildren();
      for (const { kind, id } of choices) {
        const item = document.createElement('button');
        item.type = 'button';
        item.textContent = kind + ' · ' + id;
        const wizard = event.target.closest('.team-wizard');
        item.onclick = () => open(kind, id, !!wizard, wizard?.dataset.inspectTeam);
        menu.append(item);
      }
      bar.parentElement.append(menu);
      menu.style.left = Math.max(0, Math.min(event.clientX, innerWidth - menu.offsetWidth)) + 'px';
      menu.style.top = Math.max(0, Math.min(event.clientY, innerHeight - menu.offsetHeight)) + 'px';
      menu.firstChild.focus();
    }, true);
  }
})();
