// Bind before the application scripts register additional listeners. Resolve
// their functions at dispatch time, as controls can be used after startup.
(() => {
    const on = (selector, type, listener) => document.querySelector(selector).addEventListener(type, listener);
    const click = (selector, listener) => on(selector, 'click', listener);

    for (const panel of ['settings', 'jobs', 'rules', 'schedules', 'pins']) {
        click('#' + panel + '-toggle', () => selectSidePanel(panel));
    }
    click('#help-btn', () => toggleHelp());
    click('#session-jump-btn', () => jumpToSessionChannel());
    click('#session-end-btn', event => toggleEndSessionConfirm(event));
    click('.action-error-close', event => { event.currentTarget.parentElement.hidden = true; });
    click('#channel-sidebar-add', () => showChannelCreateDialog());
    click('#load-earlier-btn', () => loadEarlierMessages());
    click('#session-launch-btn', () => showSessionLauncher());
    on('#mic', 'mousedown', event => event.preventDefault());
    click('#mic', () => toggleVoice());
    click('#send', () => sendMessage());
    click('#schedule-btn', event => toggleSchedulePopover(event));
    click('.sched-pop-close', () => closeSchedulePopover());
    for (const field of ['date', 'hour', 'minute', 'ampm', 'rel-h', 'rel-m']) {
        on('#sched-' + field, 'change', () => updateSchedulePopoverState());
    }
    on('#sched-relative', 'change', () => toggleRelativeFields());
    on('#sched-recurring', 'change', () => toggleRecurringFields());
    for (const group of document.querySelectorAll('.sched-num-btns')) {
        const id = group.previousElementSibling.id;
        const step = delta => id === 'sched-interval-val' ? stepSchedNum(delta) : stepNumInput(id, delta);
        group.firstElementChild.addEventListener('click', () => step(1));
        group.lastElementChild.addEventListener('click', () => step(-1));
    }
    click('.sched-pop-cancel', () => closeSchedulePopover());
    click('.sched-pop-submit', () => submitSchedulePopover());
    click('.jobs-back-btn', () => jobsBack());
    click('[aria-label="Schedule a message"]', event => {
        toggleSchedulePopover(event);
        document.getElementById('input').focus();
    });
    click('.rules-remind-btn', () => remindAgents());
    click('[aria-label="Add Rule"]', () => showCreateRule());
    click('[aria-label="Export history"]', () => exportHistory());
    click('#import-history-btn', () => document.getElementById('import-file').click());
    on('#import-file', 'change', event => importHistory(event.currentTarget));
    click('#scroll-anchor', () => scrollToBottom());
})();
