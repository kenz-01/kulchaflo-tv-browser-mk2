import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source = readFileSync(new URL(
  '../../../app-gv/src/main/java/com/kulchaflo/tv/mk2/gv/app/GeckoBrowserActivity.kt', import.meta.url), 'utf8');

test('diagnostic registration and input preserve normal overlay, pointer and media routing', () => {
  const probeGuard = source.split('private fun publisherEntryProbeEnabled()')[1].split('private fun handlePublisherEntryProbeIntent')[0];
  assert.match(probeGuard, /BuildConfig\.DEBUG && BuildConfig\.FLAVOR in setOf\("universal", "emulatorX86"\)/);
  const registration = source.split('private fun handlePublisherEntryProbeIntent')[1].split('private fun publisherEntryRoute')[0];
  assert.match(registration, /!publisherEntryProbeEnabled\(\)/);
  assert.match(source, /if \(type == "publisher-entry-focus"\) \{\s+if \(!publisherEntryProbeEnabled\(\)\) return/);
  assert.doesNotMatch(registration, /dispatchKulchaFloSiteFocusAction|loadUri|dispatchKeyEvent/);
  const dispatch = source.split('override fun dispatchKeyEvent')[1].split('private fun maybeHandleTttTegoPlayAssistOk')[0];
  assert.doesNotMatch(dispatch, /publisher|probe/i);
  const site = dispatch.indexOf('!pointerAssistModeActive && handleKulchaFloSiteFocusInput(event)');
  assert.ok(site > 0);
  for (const guard of ['handleTabsOverlayInput(event)', 'handlePromotedPointerInput(event)',
    'browserMediaController.handleMediaKey(event)', 'maybeHandleBrowserFullscreenPointerInput(event)']) {
    assert.ok(dispatch.indexOf(guard) >= 0 && dispatch.indexOf(guard) < site);
  }
  assert.match(dispatch, /pointerAssistModeActive && handlePointerInput\(event\)/);
});

test('shared activation follows the normal href once and only confirms the original anchor', () => {
  const begin = source.indexOf("                if(action==='activate'){", source.indexOf('var observePublisherFocus'));
  const block = source.slice(begin, source.indexOf("                if(action==='left'", begin));
  for (const scenario of ['same', 'replaced', 'changed_href', 'changed_focus', 'ambiguous', 'ordinary']) {
    const href = 'https://znsbahamas.com/';
    const original = {href, querySelector: () => null};
    const target = scenario === 'replaced' ? {...original} : original;
    const state = {publisherSelection: {nonce: 'nonce', item: original, anchor: original, href}};
    if (scenario === 'changed_href') target.href += '?utm_source=KulchaFlo';
    const receipts = [];
    const navigations = [];
    const location = {get href() {return 'catalog';}, set href(value) {navigations.push(value);}};
    vm.runInNewContext(`(function(){${block}})()`, {
      action: 'activate', rails: [{items: [target]}], activeItem: 0, activeRail: 0,
      window: {location}, location, pageUrl: 'catalog', publisherNonce: scenario === 'ordinary' ? '' : 'nonce',
      state, current: scenario === 'changed_focus' ? {} : target, focusItem: () => target,
      anchorFor: (item) => item,
      matchingPublisherAnchors: () => scenario === 'ambiguous' ? [target, {}] : [target],
      publisherReceipt: (status) => receipts.push(status),
    });
    assert.deepEqual(navigations, [target.href], scenario);
    assert.deepEqual(receipts, scenario === 'ordinary' ? [] :
      [scenario === 'same' ? 'confirmed' : 'selection_changed'], scenario);
  }
});
