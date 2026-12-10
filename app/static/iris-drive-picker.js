let irisPickerLibrary;

// Optional prepared set: /dashboard?pickerFiles=<id>,<id>,... opens the Picker on exactly those items,
// whatever folder they are in, so one list can be reused for each Google account. Read at load, before the
// dashboard script tidies the address bar.
const irisPreparedFileIds = (new URLSearchParams(window.location.search).get('pickerFiles') || '')
  .split(',').map(id => id.trim()).filter(id => /^[A-Za-z0-9_-]{10,128}$/.test(id));

function loadIrisDrivePicker() {
  if (!irisPickerLibrary) {
    irisPickerLibrary = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = 'https://apis.google.com/js/api.js';
      script.onerror = () => reject(new Error('Google Picker could not load.'));
      script.onload = () => gapi.load('picker', {
        callback: resolve,
        onerror: () => reject(new Error('Google Picker could not load.')),
        ontimeout: () => reject(new Error('Google Picker took too long to load.')),
        timeout: 15000,
      });
      document.head.append(script);
    }).catch(error => {
      irisPickerLibrary = undefined;
      throw error;
    });
  }
  return irisPickerLibrary;
}

// options.ids: open the Picker on exactly these items (a prepared batch); options.onPicked(docs) runs after Select.
async function openIrisDrivePicker(account, button, options = {}) {
  const ids = options.ids || irisPreparedFileIds;
  button.disabled = true;
  try {
    const [credentials] = await Promise.all([
      api('POST', '/servers/iris/picker/token', { account }),
      loadIrisDrivePicker(),
    ]);
    const picker = google.picker;
    const files = new picker.DocsView(picker.ViewId.DOCS)
      .setIncludeFolders(true)
      .setSelectFolderEnabled(true);
    if (ids.length) files.setFileIds(ids.join(','));
    new picker.PickerBuilder()
      .addView(files)
      .enableFeature(picker.Feature.MULTISELECT_ENABLED)
      .setOAuthToken(credentials.access_token)
      .setDeveloperKey(credentials.developer_key)
      .setAppId(credentials.app_id)
      .setOrigin(window.location.origin)
      .setTitle(options.title || (ids.length
        ? 'Choose the ' + ids.length + ' prepared items for Iris'
        : 'Choose Drive files for Iris'))
      .setCallback(response => {
        if (response.action === picker.Action.PICKED) {
          const count = response.docs.length;
          flash(count === 1 ? '1 Drive item selected for Iris.' : count + ' Drive items selected for Iris.', true);
          button.disabled = false;
          if (options.onPicked) options.onPicked(response.docs);
        } else if (response.action === picker.Action.CANCEL) {
          button.disabled = false;
        }
      })
      .build()
      .setVisible(true);
  } catch (error) {
    flash(error.message, false);
    button.disabled = false;
  }
}

document.addEventListener('click', event => {
  const button = event.target.closest?.('button[data-iris-drive-picker]');
  if (button) openIrisDrivePicker(decodeURIComponent(button.dataset.irisDrivePicker), button);
});

// ---- Prepared sets: the files an account should grant after moving to limited Drive access ----

async function irisSetAction(action, account, button) {
  button.disabled = true;
  try {
    if (action === 'check') {
      flash('Checking which prepared files ' + account + ' can already open...', true);
      const { set } = await api('POST', '/servers/iris/picker/sets/check', { account });
      flash(set.pending ? set.pending + ' prepared files still need choosing.' : 'Every prepared file is already available.', true);
    } else if (action === 'choose') {
      const batch = await api('GET', '/servers/iris/picker/sets/batch?account=' + encodeURIComponent(account));
      if (!batch.ids.length) { flash('Every prepared file is already available.', true); return loadServers({ force: true }); }
      await openIrisDrivePicker(account, button, {
        ids: batch.ids,
        title: 'Prepared files for Iris: select all (Ctrl+A), then Select. Pass 1 of ' + batch.batches,
        onPicked: async () => {
          try {
            const { set } = await api('POST', '/servers/iris/picker/sets/picked', { account, ids: batch.ids });
            flash(set.pending ? set.pending + ' prepared files left (' + set.batches + ' more).' : 'All prepared files are done.', true);
          } catch (error) { flash(error.message, false); }
          loadServers({ force: true });
        },
      });
      return;
    } else if (action === 'dismiss') {
      if (!confirm('Stop offering the files still waiting for ' + account + '? Use this for files that never show up in the picker.')) return;
      await api('POST', '/servers/iris/picker/sets/dismiss', { account });
    } else if (action === 'remove') {
      if (!confirm('Forget the prepared files list for ' + account + '? Files already granted stay granted.')) return;
      await api('DELETE', '/servers/iris/picker/sets?account=' + encodeURIComponent(account));
    }
    await loadServers({ force: true });
  } catch (error) {
    flash(error.message, false);
  } finally {
    button.disabled = false;
  }
}

function irisSetForm(account, container) {
  if (container.querySelector('.iris-set-form')) return;
  const form = document.createElement('form');
  form.className = 'iris-set-form';
  const sources = (window.irisAccountsForSets || []).map(a =>
    '<option' + (a === account ? ' selected' : '') + '>' + escapeText(a) + '</option>').join('');
  form.innerHTML =
    '<label>Folders this account works in (Drive links or IDs, one per line)</label>' +
    '<textarea name="folders" rows="3" required></textarea>' +
    '<label>Read the folders with (an account that still has full Drive access)</label>' +
    '<select name="source">' + sources + '</select>' +
    '<div class="account-actions"><button type="submit" class="set-btn">Prepare files</button>' +
    '<button type="button" class="set-btn" data-cancel>Cancel</button></div>';
  form.querySelector('[data-cancel]').onclick = () => form.remove();
  form.onsubmit = async event => {
    event.preventDefault();
    const submit = form.querySelector('[type=submit]');
    submit.disabled = true;
    flash('Reading the folders. Large folders take a minute...', true);
    try {
      const { set } = await api('POST', '/servers/iris/picker/sets', {
        account, source_account: form.source.value, folders: form.folders.value.split('\n'),
      });
      flash('Prepared ' + set.total + ' items for ' + account + '.', true);
      form.remove();
      loadServers({ force: true });
    } catch (error) {
      flash(error.message, false);
      submit.disabled = false;
    }
  };
  container.append(form);
}

document.addEventListener('click', event => {
  const button = event.target.closest?.('button[data-iris-set]');
  if (!button) return;
  const account = decodeURIComponent(button.dataset.irisSetAccount);
  if (button.dataset.irisSet === 'build') irisSetForm(account, button.closest('.account-card'));
  else irisSetAction(button.dataset.irisSet, account, button);
});
