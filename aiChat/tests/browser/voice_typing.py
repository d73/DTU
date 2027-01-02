"""Voice editing/lifecycle regression checks in the real browser UI.

Run an isolated aiChat server, install Playwright/Chromium in a test env,
then run: python tests/browser/voice_typing.py http://127.0.0.1:PORT
This clicks/types in the app and sends one uniquely named test message.
SpeechRecognition is replaced at the browser API boundary: these checks do
not test microphone hardware, recognition accuracy, or the speech service.
"""
import argparse
import time
import uuid

from playwright.sync_api import expect, sync_playwright

SPEECH_API = r"""
localStorage.setItem('help_seen', '1');
window.speech = {runs: [], autoStart: true, autoEnd: true, failStart: false};
class FakeSpeechRecognition {
    constructor() {
        this.running = false;
        this.starts = 0;
        this.aborts = 0;
        speech.runs.push(this);
    }
    emit(type, data = {}) { this['on' + type]?.call(this, {type, ...data}); }
    start() {
        if (speech.failStart || this.running) throw new Error('start failed');
        this.running = true;
        this.starts++;
        if (speech.autoStart) queueMicrotask(() => this.emit('start'));
    }
    end() { this.running = false; this.emit('end'); }
    abort() {
        this.aborts++;
        this.running = false;
        if (speech.autoEnd) queueMicrotask(() => {
            this.emit('error', {error: 'aborted'});
            this.emit('end');
        });
    }
    stop() {
        this.running = false;
        if (speech.autoEnd) queueMicrotask(() => this.emit('end'));
    }
    result(text, final = true) {
        const result = [{transcript: text}];
        result.isFinal = final;
        this.emit('result', {resultIndex: 0, results: [result]});
    }
}
window.SpeechRecognition = FakeSpeechRecognition;
"""


def speech(page, text, index=-1, final=True):
    page.evaluate('([text, index, final]) => speech.runs.at(index).result(text, final)',
                  [text, index, final])


def manual_edit(page):
    page.locator('#input').fill('Original')
    page.locator('#mic').click()
    speech(page, 'first')
    page.locator('#input').fill('Edited')
    speech(page, 'first and more', index=0)
    expect(page.locator('#input')).to_have_value('Edited')
    page.wait_for_function('() => speech.runs.length === 2')
    speech(page, 'fresh words')
    expect(page.locator('#input')).to_have_value('Edited fresh words')


def automatic_restart(page):
    page.locator('#input').fill('Original')
    page.locator('#mic').click()
    speech(page, 'first')
    page.evaluate("speech.runs.at(-1).emit('error', {error: 'no-speech'}); speech.runs.at(-1).end()")
    speech(page, 'second')
    expect(page.locator('#input')).to_have_value('Original first second')


def interim_results(page):
    page.locator('#input').fill('Notes:\n')
    page.locator('#mic').click()
    speech(page, 'brown', final=False)
    speech(page, 'brown fox', final=False)
    speech(page, 'brown fox')
    expect(page.locator('#input')).to_have_value('Notes:\nbrown fox')
    page.evaluate("""() => {
        const first = [{transcript: 'brown fox'}]; first.isFinal = true;
        const second = [{transcript: ' jumps'}]; second.isFinal = false;
        speech.runs.at(-1).emit('result', {resultIndex: 1, results: [first, second]});
    }""")
    expect(page.locator('#input')).to_have_value('Notes:\nbrown fox jumps')
    expect(page.locator('#send')).to_have_attribute('aria-disabled', 'true')
    page.locator('#input').fill('@all Notes:')
    expect(page.locator('#send')).to_have_attribute('aria-disabled', 'false')
    expect(page.locator('.send-group')).not_to_have_class('send-group inactive')


def stopped_result(page):
    page.locator('#mic').click()
    speech(page, 'before stop')
    page.locator('#mic').click()
    page.locator('#input').fill('Edited after stop')
    speech(page, 'late unwanted words', index=0)
    expect(page.locator('#input')).to_have_value('Edited after stop')


def stop_during_startup(page):
    page.evaluate('speech.autoStart = false; speech.autoEnd = false')
    page.locator('#mic').click()
    page.locator('#mic').click()
    assert page.evaluate('speech.runs.length') == 1
    page.evaluate("speech.runs[0].emit('start'); speech.runs[0].result('late startup'); speech.runs[0].end()")
    expect(page.locator('#mic')).to_have_attribute('aria-pressed', 'false')
    expect(page.locator('#input')).to_have_value('')


def send_while_listening(page):
    marker = '@all Voice test ' + uuid.uuid4().hex[:8]
    page.locator('#input').fill(marker)
    page.locator('#mic').click()
    speech(page, 'spoken')
    page.locator('#send').click()
    speech(page, 'spoken and late', index=0)
    expect(page.locator('#input')).to_have_value('')
    page.wait_for_function('() => speech.runs.length === 2')
    speech(page, 'next message')
    expect(page.locator('#input')).to_have_value('next message')
    expect(page.locator('.msg-text').filter(has_text=marker.removeprefix('@all ') + ' spoken')).to_have_count(1)


def stale_callbacks(page):
    page.locator('#mic').click()
    page.evaluate('speech.autoEnd = false')
    page.locator('#mic').click()
    page.locator('#mic').click()
    page.evaluate("""speech.runs[0].emit('error', {error: 'not-allowed'});
        speech.runs[0].end(); speech.runs[0].result('old');""")
    expect(page.locator('#mic')).to_have_attribute('aria-pressed', 'true')
    speech(page, 'new recording')
    expect(page.locator('#input')).to_have_value('new recording')


def denied_permission(page):
    dialogs = []
    page.on('dialog', lambda dialog: (dialogs.append(dialog.message), dialog.accept()))
    page.locator('#input').fill('Keep this')
    page.locator('#mic').click()
    page.evaluate("speech.runs.at(-1).emit('error', {error: 'not-allowed'})")
    expect(page.locator('#mic')).to_have_attribute('aria-pressed', 'false')
    expect(page.locator('#input')).to_have_value('Keep this')
    assert len(dialogs) == 1


def start_failure(page):
    page.evaluate('speech.failStart = true')
    page.locator('#mic').click()
    expect(page.locator('#mic')).to_have_attribute('aria-pressed', 'false')
    page.evaluate('speech.failStart = false')
    page.locator('#mic').click()
    speech(page, 'retry works')
    expect(page.locator('#input')).to_have_value('retry works')


# Each rapid-edit case has its own page. All offsets use that page's virtual clock.
EDIT = 'Edited quickly'
EXPECTED = EDIT + ' new words'
ACTIVE_RUN = '() => speech.runs.at(-1).running'


def watch_edit(page):
    page.evaluate("""() => {
        const field = document.querySelector('#input');
        let inputs = 0, key, result, insert, selection, inResult = false;
        field.addEventListener('keydown', () => { key = performance.now(); });
        field.addEventListener('input', event => {
            if (event.isTrusted) inputs++;
            if (inResult) insert = performance.now();
        });
        const select = field.setSelectionRange.bind(field);
        field.setSelectionRange = (...args) => {
            selection = performance.now();
            return select(...args);
        };
        const proto = speech.runs[0].constructor.prototype;
        const deliver = proto.result;
        proto.result = function (...args) {
            result = performance.now();
            inResult = true;
            try { return deliver.apply(this, args); }
            finally { inResult = false; }
        };
        speech.editStats = () => {
            const offset = stamp => stamp == null || key == null ? null : Math.round(stamp - key);
            return [field.value.length, inputs, document.activeElement === field, speech.runs.length,
                    speech.runs.reduce((n, run) => n + run.aborts, 0), speech.runs.at(-1).running,
                    offset(result), offset(insert), offset(selection)];
        };
    }""")


def edit_failure(page):
    fields = ('length', 'inputs', 'focused', 'runs', 'aborts', 'active', 'result_ms', 'insert_ms', 'selection_ms')
    try:
        values = page.evaluate('speech.editStats()')
        stats = {name: value for name, value in zip(fields, values, strict=True) if type(value) in (bool, int)}
    except Exception:  # noqa: BLE001 - never expose page or exception text in failure diagnostics.
        stats = {}
    return f'expected_length={len(EXPECTED)} keys={len(EDIT)} stats={stats}'


def check_rapid_edit(page, errors, *, mid_edit):
    stage = 'mic'
    try:
        page.locator('#mic').click()
        speech(page, 'old words')
        stage = 'clear'
        page.clock.pause_at(time.time() + 10)
        field = page.locator('#input')
        field.fill('')
        watch_edit(page)
        stage = 'type'
        if mid_edit:
            field.press_sequentially(EDIT[:7], delay=20)
            stage = 'mid_pause'
            page.clock.run_for(251)
            stage = 'type'
            field.press_sequentially(EDIT[7:], delay=20)
            # Run 2 started during the pause and the next edit aborted it.
            stage = 'active_guard'
            assert page.evaluate('speech.runs.length === 2 && speech.runs[1].aborts === 1')
            assert not page.evaluate(ACTIVE_RUN)
            stage = 'stale_result'
            speech(page, 'stale words', index=1)
            assert field.input_value() == EDIT
        else:
            field.press_sequentially(EDIT, delay=20)
        stage = 'debounce'
        page.clock.run_for(251)
        stage = 'active_guard'
        assert page.evaluate(ACTIVE_RUN)
        stage = 'fresh_result'
        speech(page, 'new words')
        stage = 'final_value'
        expect(field).to_have_value(EXPECTED)
        stage = 'run_count'
        assert page.evaluate('speech.runs.length') == (3 if mid_edit else 2)
        stage = 'page_errors'
        assert not errors
    except Exception as error:  # noqa: BLE001 - omit text-bearing Playwright messages.
        raise AssertionError(f'stage={stage} type={type(error).__name__} {edit_failure(page)}') from None


def rapid_typing(page, errors):
    check_rapid_edit(page, errors, mid_edit=False)


def rapid_typing_mid_edit(page, errors):
    check_rapid_edit(page, errors, mid_edit=True)


RAPID_CHECKS = (rapid_typing, rapid_typing_mid_edit)


def test_edit_redaction():
    from traceback import format_exception
    from unittest.mock import Mock

    page = Mock()
    page.evaluate.return_value = [14, 14, True, 2, 2, False, -10, 'private', None]
    page.locator.return_value.fill.side_effect = TimeoutError('private')
    try:
        rapid_typing(page, [])
    except AssertionError as error:
        assert 'private' not in ''.join(format_exception(error))
        assert 'stage=clear type=TimeoutError' in str(error)
        assert "'result_ms': -10" in str(error)
    else:
        raise AssertionError('missing failure')


def stop_during_edit_restart(page):
    page.locator('#mic').click()
    speech(page, 'old words')
    page.clock.pause_at(time.time() + 10)
    page.locator('#input').fill('Keep edit')
    assert page.evaluate('speech.runs[0].aborts') == 1
    page.locator('#mic').click()
    page.clock.run_for(251)
    assert page.evaluate('speech.runs.length') == 1
    expect(page.locator('#mic')).to_have_attribute('aria-pressed', 'false')
    expect(page.locator('#input')).to_have_value('Keep edit')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url', help='URL of the isolated test app')
    args = parser.parse_args()
    test_edit_redaction()
    checks = [manual_edit, automatic_restart, interim_results, stopped_result,
              stop_during_startup, send_while_listening, stale_callbacks,
              denied_permission, start_failure, *RAPID_CHECKS, stop_during_edit_restart]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for check in checks:
                page = browser.new_page(viewport={'width': 1280, 'height': 900})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))  # noqa: B023 - Each page closes before the next error list is created.
                if check in RAPID_CHECKS or check is stop_during_edit_restart:
                    page.clock.install()
                page.add_init_script(SPEECH_API)
                try:
                    page.goto(args.url)
                    page.locator('#loading-indicator.hidden').wait_for(state='attached')
                    page.evaluate("applyAgentConfig({tester: {label: 'Tester', color: '#123456'}})")
                    if check in RAPID_CHECKS:
                        check(page, errors)
                    else:
                        check(page)
                        assert not errors, errors
                    print(f'PASS {check.__name__}', flush=True)
                finally:
                    page.close()
        finally:
            browser.close()


if __name__ == '__main__':
    main()
