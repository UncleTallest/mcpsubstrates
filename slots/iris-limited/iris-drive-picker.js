let irisPickerLibrary;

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

async function openIrisDrivePicker(account, button) {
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
    new picker.PickerBuilder()
      .addView(files)
      .enableFeature(picker.Feature.MULTISELECT_ENABLED)
      .setOAuthToken(credentials.access_token)
      .setDeveloperKey(credentials.developer_key)
      .setAppId(credentials.app_id)
      .setOrigin(window.location.origin)
      .setTitle('Choose Drive files for Iris')
      .setCallback(response => {
        if (response.action === picker.Action.PICKED) {
          const count = response.docs.length;
          flash(count === 1 ? '1 Drive item selected for Iris.' : count + ' Drive items selected for Iris.', true);
          button.disabled = false;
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
