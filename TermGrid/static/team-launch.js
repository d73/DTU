import { deployWithProgress } from './deployment.js';
import { PAGE } from './team-model.js';
import { button, esc, iconButton } from './team-ui.js';

async function reviewStop({ dialog, request }, activeTeam, incoming, chatFirst) {
  const payload = { outgoing: activeTeam, incoming, chatFirst };
  const panel = document.createElement('dialog');
  panel.className = 'writing shutdown';
  panel.setAttribute('aria-label', 'Review sessions');
  const refresh = async () => {
    const confirm = await request('/transition', payload);
    if (!dialog.open) return;
    const sessions = confirm.sessions.panes;
    if (!activeTeam && !sessions.length) {
      result = confirm;
      return;
    }
    const source = esc(activeTeam || 'this layout');
    panel.innerHTML = `<h2>${incoming ? 'Switch from ' + source + ' to ' + esc(incoming) + '?' : 'Stop ' + source + '?'}</h2>
        <p>This closes every terminal in ${source}. Save any unfinished work first.</p>
        <div class="scroll">${
          sessions
            .map(
              (p) => `<div class="row"><b>${esc(p.name)}</b>
        <span>${esc(p.status === 'running' ? 'Running · Activity unknown' : p.status[0].toUpperCase() + p.status.slice(1))}</span></div>`,
            )
            .join('') || '<p>No terminal sessions</p>'
        }</div>
        <p>${incoming ? esc(incoming) + ' passed preflight. It will start only after shutdown is verified.' : 'Your roster and settings will be kept.'}</p>
        <div role="alert"></div><div class="tools">${button('cancel', 'Cancel', 'quiet')}${button('wait', 'Wait and recheck')}
        <div class="grow"></div>${button('stop', incoming ? 'Stop and switch' : 'Stop team', 'primary')}</div>`;
    panel.onclick = async (e) => {
      e.stopPropagation();
      const action = e.target.dataset.do;
      if (action === 'cancel') return panel.close();
      if (!['wait', 'stop'].includes(action)) return;
      panel.querySelectorAll('button').forEach((b) => (b.disabled = true));
      if (action === 'stop') {
        result = confirm;
        panel.close();
        return;
      }
      try {
        await refresh();
      } catch (err) {
        panel.querySelector('[role=alert]').textContent = err.message;
        panel.querySelectorAll('button:not(.primary)').forEach((b) => (b.disabled = false));
      }
    };
  };
  let result = null;
  dialog.inert = true;
  try {
    await refresh();
  } finally {
    dialog.inert = false;
  }
  if (result) return { ...payload, confirm: result };
  dialog.append(panel);
  panel.showModal();
  await new Promise((resolve) => (panel.onclose = resolve));
  panel.remove();
  return result ? { ...payload, confirm: result } : null;
}

export function list({ draft, saved, directory, activeTeam, activeTeams = [activeTeam], recoveryTeams = [], standalone }) {
  function teamRow(name, index) {
    const { members } = directory.teams[name];
    const count = Object.keys(members).length;
    const allOnLeave = Object.keys(members).every(agent => directory.agents[agent].status === 'on_leave');
    const label = esc(name);
    const running = activeTeam === name || activeTeams.includes(name);
    const recovery = recoveryTeams.includes(name);
    const canStop = !standalone && activeTeam === name && !recovery;
    const attrs = 'data-index="' + index + '"';
    const edit = iconButton('edit', 'Edit ' + name, 'M4 16 16 4l4 4L8 20l-5 1zM14 6l4 4', '', attrs);
    const middle = running
      ? iconButton('stop', canStop ? 'Stop team' : 'Stop unavailable here', 'M5 5h14v14H5z', '', canStop ? '' : 'disabled')
      : iconButton('delete', 'Delete ' + name, 'M3 6h18M9 3h6M5 9l1 12h12l1-12M10 10v7M14 10v7', '', attrs);
    const run = iconButton('deploy', running ? 'Running ' + name : 'Deploy ' + name, 'M6 4l13 8-13 8z',
      running ? 'primary' : '', attrs + (running ? ' disabled aria-pressed="true"' : recovery || allOnLeave ? ' disabled' : ''));
    const status = recovery ? '<small>Verify this team’s previous shutdown</small>' :
      running ? '<span class="tag">' + (canStop ? 'Running here' : 'Running') + '</span>' :
      allOnLeave ? '<small>All members on leave</small>' : '';
    return `<div class="row summary team-entry" data-inspect-team="${label}">
      <div><b>${label}</b><p>${count} member${count === 1 ? '' : 's'}</p>${status}</div>
      <div class="tools">${edit}${middle}${run}</div>
    </div>`;
  }
  const create = iconButton('new', 'Create team', 'M12 5v14M5 12h14', 'primary');
  return `<div class="row"><h2>Saved teams</h2>${create}</div>
      ${draft ? button('resume', 'Resume draft') + ' ' + button('delete-draft', 'Delete draft', 'quiet') : ''}
      ${saved.map(teamRow).join('') || '<p>No saved teams yet. Create a team to get started.</p>'}`;
}

export function finish({ standalone, preview, imported, team, rows, activeTeam, activeTeams = [activeTeam], path }) {
  if (activeTeams.includes(team.trim())) {
    return `<div class="center"><h2>${esc(team)} saved</h2>
      <p>Stop this team, then launch it again to apply changes.</p>
      ${standalone || activeTeam !== team.trim() ? '' : button('stop', 'Stop team', 'primary')}</div>`;
  }
  if (rows.every(row => row.status === 'on_leave')) {
    return `<div class="center"><h2>${esc(team)} saved</h2><p>All members on leave. Return a member before launching.</p></div>`;
  }
  const count = new Set([
    ...preview.map((p) => p.workspace),
    ...(imported?.workspaces || []).map((s) => s.workspace),
  ]).size;
  const actions = standalone ? button('deploy', 'Deploy', 'primary') :
    button('launch', activeTeam ? 'Switch team' : 'Launch team', 'primary');
  return `<div class="center"><div class="check">✓</div><h2>${esc(team)} is ready</h2>
      <p>${rows.length} member${rows.length === 1 ? '' : 's'} · ${count} workspace${count === 1 ? '' : 's'}</p>
      <div class="tools">${actions}</div><small title="${esc(path)}">Saved to ${esc(path)}</small></div>`;
}

export async function launchAction(state, ui, action, i) {
  const { dialog, post, transport } = ui;
  const { page, team, saved } = state;
  const name = action === 'stop' ? null : page === PAGE.COMPLETE ? team.trim() : saved[i];
  const { activeTeam } = state;
  if (name === activeTeam) return dialog.close();
  const chatFirst = true;
  if (state.standalone) {
    const status = ui.find('[role=alert]');
    status.textContent = 'Starting ' + name + '…';
    await post('/deploy', { team: name, revision: state.revision, chatFirst });
    status.textContent = 'Launch requested for ' + name + '. The saved teams list updates automatically.';
    return;
  }
  const payload = await reviewStop(ui, activeTeam, name, chatFirst);
  if (!payload) return;
  dialog.inert = true;
  const pending = document.createElement('button');
  if (name && payload.confirm.meetingSpace) {
    pending.className = 'tab';
    pending.disabled = true;
    pending.setAttribute('aria-busy', 'true');
    pending.textContent = payload.confirm.meetingSpace + ' · Starting…';
    document.querySelector('.tabs')?.append(pending);
  }
  const status = dialog.querySelector('[role=alert]');
  if (status) status.textContent = name ? 'Starting ' + name + '…' : 'Stopping team…';
  try {
    await transport.flushLayout?.();
    transport.transitionPending = true;
    if (payload.confirm.deployment && transport.refreshWorkspaces) {
      if (transport.canVerifyDeployment?.() === false)
        throw new Error('Restart with the updated desktop to verify workspace readiness before deploying.');
      await deployWithProgress(ui, payload, async progress => {
        await transport.refreshWorkspaces(progress);
        dialog.close();
      });
      return;
    }
    const result = await post('/transition', payload);
    if (result?.refreshWorkspaces && transport.refreshWorkspaces) {
      await transport.refreshWorkspaces();
      dialog.close();
      return;
    }
    // The listener stays on this port while the service drains the previous layout.
    const deadline = Date.now() + 150000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 300));
      try {
        await transport.bootstrap({ signal: AbortSignal.timeout(2500) });
      } catch {
        if (transport.sessionChanged) return;
        // Shutdown temporarily interrupts requests.
      }
    }
    throw new Error('Could not verify the new session. Reopen TermGrid and check the service log.');
  } finally {
    transport.transitionPending = false;
    pending.remove();
    dialog.inert = false;
  }
}
