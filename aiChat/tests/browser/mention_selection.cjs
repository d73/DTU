const { test } = require('node:test');
const assert = require('node:assert/strict');
const { draftRecipients, editRecipients, replyRecipients, hasRecipient, roleMatcher } = require('../../static/composer/mentions.js');

test('selection adds only missing full names and ignores code', () => {
    const changes = new Map([['a1', true], ['a2', true]]);
    const text = editRecipients('@a10 @A2 review `@a1`', changes);
    assert.equal(text, '@a1 @a10 @A2 review `@a1`');
    assert.equal(editRecipients(text, changes), text);
    assert.deepEqual([...draftRecipients(text).targets], ['a1', 'a10', 'a2']);
    assert.equal(draftRecipients(text).prompt, 'review `@a1`');
});

test('clearing a group leaves other recipients and ordinary text intact', () => {
    const text = editRecipients('@A1 @a10 check @a1 and `@a1`', new Map([['a1', false]]));
    assert.equal(text, '@a10 check and `@a1`');
    assert.deepEqual([...draftRecipients(text).targets], ['a10']);
});

test('reply starts with just the sender once', () => {
    const changes = replyRecipients({ a1: {}, a2: {} }, 'a2');
    assert.equal(editRecipients('@all @a1 @a2 @a2 hello', changes), '@a2 hello');
    assert.equal(editRecipients('hello', changes), '@a2 hello');
});

test('typed roles enable sending without rewriting or resolving recipients', () => {
    const roles = roleMatcher(new Set(['architect', 'ux-lead', 'UX Lead', 'C++', 'worker']));
    const groups = new Map([['assembly', { members: ['worker'] }]]);
    const eligible = text => hasRecipient(text, ['worker'], groups, roles);
    for (const text of ['@Architect', '@UX-Lead', '@ux lead!', '@C++', '@assembly', '@worker']) {
        assert.equal(eligible(text), true, text);
    }
    for (const text of ['@unknown', '@ux lead2', '@architect-x', 'x@architect', '`@UX Lead`', '@CCC']) {
        assert.equal(eligible(text), false, text);
    }
    assert.equal(hasRecipient('@architect', [], groups, roles), false);
    assert.equal(hasRecipient('@architect', ['worker'], groups), false);
    assert.deepEqual([...draftRecipients('@architect').targets], ['architect']);
});
