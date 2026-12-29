/* Photo OCR — entry module: boots the SPA and wires every DOM event.
 *
 * Loaded by index.html as <script type="module">. The other modules
 * expose pure-ish functions; this file is the only place that attaches
 * event listeners and owns the boot sequence. */

'use strict';

import {
  state,
  els,
  toast,
  tokenFromUrl,
  readToken,
  writeToken,
  THEME_KEY,
  TAB_KEY,
  HISTORY_PAGE_SIZE,
} from './state.js';
import { api, jsonApi, setSignInHandler } from './api.js';
import { initRestartSheet, openRestartSheet } from './_vendored/shell/page-foot/restart-sheet.js';
import { initStartupUpdate } from './_vendored/shell/page-foot/startup-update.js';
import { bindSecuritySettings } from './_vendored/access/security-settings/security-settings.js';
import { bindAutoUpdate } from './_vendored/shell/auto-update/auto-update.js';
import {
  handleFilePick,
  renderThumbnails,
  renderTakeOptions,
  renderHeadline,
  openModelPicker,
  openStylePicker,
  openTakeMoreSheet,
  showPhotosView,
  setupDragDrop,
} from './capture/capture.js';
import { extract, copyExtracted, renderExtracted, resetTake, retryMissing } from './capture/extract.js';
import {
  loadHistory,
  cleanAllHistory,
  onSearchInput,
  refreshHistoryView,
} from './history/sessions.js';
import { fetchConfig, initSettings, loadVersion, refreshDataStructure } from './settings/settings.js';
import { icon } from './_vendored/shell/icons/icons.js';
import { initNavTabs } from './_vendored/shell/nav/nav-tabs.js';
import { initUsageLog } from './_vendored/data/usage-log/usage-log.js';
import { bindTextSize } from './_vendored/shell/text-size/text-size.js';
import { switchEl, setSwitch } from './_vendored/controls/switch/switch.js';
import { initBuildWatch } from './_vendored/shell/build-watch/build-watch.js';
import {
  SHARE_PROBLEMS,
  collectSharedFiles,
  registerShareWorker,
  takeShareOutcome,
} from './capture/share_inbox.js';

// --------------------------------------------------------------- theme toggle
// Same feature as the sister apps: the pre-paint script in
// index.html applies the stored theme (or the system preference) before first
// render; this block owns the sun/moon toggle in every pane's header + persistence.
function applyTheme(dark) {
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  for (const toggle of els.themeToggles) toggle.innerHTML = icon(dark ? 'sun' : 'moon');
  localStorage.setItem(THEME_KEY, dark ? 'dark' : 'light');
}

function toggleTheme() {
  applyTheme(document.documentElement.dataset.theme !== 'dark');
}

(function initTheme() {
  const stored = localStorage.getItem(THEME_KEY);
  const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
  applyTheme(stored ? stored === 'dark' : prefersDark);
})();

for (const toggle of els.themeToggles) toggle.addEventListener('click', toggleTheme);

// Text size (A11Y-02): the zoom lock's escape. The pre-paint script in index.html
// stamps html[data-textsize]; this wires the Settings control to it.
// term-app-exempt: this app's fixed identifier
bindTextSize(document.getElementById('textSizeControl'), 'photo-ocr');

// ----------------------------------------------------------------- usage log
// Vendored local-only log of which views and controls get used (see
// _vendored/data/usage-log/README.md): posts to this app's own /api/usage/events and
// nowhere else. The bearer header rides along so a phone on the tunnel passes
// the auth gate; it is read per send, so a token set at boot is picked up.
const usage = initUsageLog({
  headers: function () {
    const token = readToken();
    return token ? { Authorization: 'Bearer ' + token } : {};
  },
});

// --------------------------------------------------------------- bottom tabs
// Vendored fleet nav (see _vendored/shell/nav/README.md): discovers the tabs
// from the markup, persists the active one so the installed PWA reopens where
// you left it, and owns the iOS pinning behaviour. Settings is no tab (fleet
// NAV-03): every pane's header gear opens it over the current tab, and a tab
// switched by code (a shared photo) closes it.
// Opening History reloads it (there is no Refresh button); before boot has
// the config the boot sequence loads it instead.
const navTabs = initNavTabs({
  storageKey: TAB_KEY,
  onChange: function (tab) {
    if (els.settingsPane.open) els.settingsPane.close();
    // Constant ids only (the usage-track ratchet); the app has these two tabs.
    if (tab === 'history') usage.trackView('history');
    else usage.trackView('capture');
    if (tab === 'history' && state.config) refreshHistoryView();
  },
});

// The Settings page is a modal <dialog> over the current tab, which keeps its
// pane and nav selection. The dialog's top layer covers everything outside it,
// so the page's one toast rides inside while it is open.
function moveToast(into) {
  into.appendChild(document.getElementById('toast'));
}
function openSettings() {
  if (els.settingsPane.open) return;
  els.settingsPane.showModal();
  els.settingsPane.scrollTop = 0;
  moveToast(els.settingsPane);
  refreshDataStructure();
  bindSecurity();
}
for (const gear of els.settingsGears) gear.addEventListener('click', openSettings);
els.settingsPane.addEventListener('close', function () { moveToast(document.querySelector('main.app')); });
els.settingsPane.querySelector('.settings-page-close')
  .addEventListener('click', function () { els.settingsPane.close(); });

// Settings > Security: the vendored Password row and its sheet. Bound on the
// first Settings open (each bind builds a sheet), so a launch costs no request.
let securityBound = false;
function bindSecurity() {
  if (securityBound) return;
  securityBound = true;
  bindSecuritySettings(document.getElementById('securityPasswordRow'), {
    fetchJson: jsonApi,
    postJson: postJson,
    restart: openRestartSheet,
  });
}

// ------------------------------------------------------- share-sheet target
// Read (and stripped from the URL) before boot, which can stop at the sign-in
// sheet; the photos stay parked until a boot gets the config and the token.
let shareOutcome = takeShareOutcome();

async function receiveShare() {
  const outcome = shareOutcome;
  shareOutcome = null;
  if (outcome === null) return;
  navTabs.setTab('capture');
  if (outcome !== 'photos') {
    toast(SHARE_PROBLEMS[outcome] || SHARE_PROBLEMS.unreadable, 'error');
    return;
  }
  let files = [];
  try {
    files = await collectSharedFiles();
  } catch (exc) {
    toast(SHARE_PROBLEMS.unreadable, 'error');
    return;
  }
  if (!files.length) {
    toast(SHARE_PROBLEMS.empty, 'error');
    return;
  }
  usage.track('capture.share');
  handleFilePick(files);
}

// The vendored sheets' POST reads the status itself (a refusal is an answer, not an error).
async function postJson(url, body) {
  let res;
  try {
    res = await api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch (exc) {
    if (exc && exc.message === 'auth required') return { status: 401, body: null };
    throw exc;
  }
  let data = null;
  try { data = await res.json(); } catch (_) { data = null; }
  return { status: res.status, body: data };
}

// ----------------------------------------------------------- boot
async function boot() {
  // Pick up ?token=…
  const fromUrl = tokenFromUrl();
  if (fromUrl) writeToken(fromUrl);

  loadVersion();
  initRestartSheet({ fetchJson: jsonApi, postJson: postJson });
  initStartupUpdate({ fetchJson: jsonApi, postJson: postJson });
  bindAutoUpdate(document.getElementById('autoUpdateRow'), { fetchJson: jsonApi, postJson: postJson })
    .then(function (shown) {
      document.getElementById('settingsUpdatesHead').hidden = !shown;
      document.getElementById('updatesGroup').hidden = !shown;
    });

  try {
    await fetchConfig();
  } catch (exc) {
    // The api wrapper opens the sign-in sheet on a 401; everything else
    // surfaces here.
    if (String(exc.message) !== 'auth required') {
      toast('Boot failed: ' + (exc.message || exc), 'error');
    }
    return;
  }
  await loadHistory(0);
  renderTakeOptions();
  renderThumbnails();
  renderExtracted();
  await receiveShare();
}

// ----------------------------------------------------------- wire up
setSignInHandler(boot);

els.cameraInput.addEventListener('change', function () {
  handleFilePick(els.cameraInput.files);
  els.cameraInput.value = '';
});
els.galleryInput.addEventListener('change', function () {
  handleFilePick(els.galleryInput.files);
  els.galleryInput.value = '';
});
// The empty take's two starts are labels for the hidden file inputs (the
// most reliable picker trigger on iOS); Enter / Space make them keyboard-
// operable like the buttons they look like.
els.takeStarts.forEach(function (start) {
  start.addEventListener('keydown', function (ev) {
    if (ev.key !== 'Enter' && ev.key !== ' ') return;
    ev.preventDefault();
    start.click();
  });
});
els.extractBtn.addEventListener('click', extract);
els.takeMore.addEventListener('click', openTakeMoreSheet);
els.takeModel.addEventListener('click', openModelPicker);
els.takeStyle.addEventListener('click', openStylePicker);
els.copyExtracted.addEventListener('click', copyExtracted);
els.newTake.addEventListener('click', resetTake);
els.showPhotos.addEventListener('click', function () { showPhotosView(true); });
els.showText.addEventListener('click', function () { showPhotosView(false); });
els.retryMissing.addEventListener('click', function () { retryMissing(state.sessionId); });
// "Save to history" is the vendored switch (the fleet ships no native
// checkboxes for on/off). On = saved, the default; its inverse is the
// session's `incognito` flag. The take's session is created on its first
// upload, before this switch is on screen, so a flip on a live take is
// written to it; a failed write puts the switch back.
const saveSwitch = switchEl(!state.incognito, {
  label: 'Save to history',
  onToggle: async function (saved, btn) {
    state.incognito = !saved;
    setSwitch(btn, saved);
    renderHeadline();
    if (!state.sessionId || state.takeAdopted) return;
    try {
      await jsonApi('/api/sessions/' + encodeURIComponent(state.sessionId), {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ incognito: !saved }),
      });
    } catch (exc) {
      state.incognito = saved;
      setSwitch(btn, !saved);
      renderHeadline();
      toast('Save to history failed: ' + (exc.message || exc), 'error');
    }
  },
});
els.saveToHistoryHost.appendChild(saveSwitch);
// The row's text is a tap target too. Not a wrapping <label>: a label around
// a button can double-fire its click on WebKit, flipping the switch back.
els.saveToHistoryLabel.addEventListener('click', function () { saveSwitch.click(); });

els.extracted.addEventListener('input', function () {
  state.extracted = els.extracted.value;
  els.copyExtracted.disabled = !state.extracted;
});

initBuildWatch({ fetchJson: jsonApi });
initSettings();
els.cleanAll.addEventListener('click', cleanAllHistory);
els.loadMoreHistory.addEventListener('click', function () {
  loadHistory(state.historyOffset + HISTORY_PAGE_SIZE);
});
if (els.historySearch) {
  els.historySearch.addEventListener('input', onSearchInput);
}

setupDragDrop();
registerShareWorker();
boot();
