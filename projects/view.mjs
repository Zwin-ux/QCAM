import { openInbox } from './inbox.mjs';

export function mount(client, providers, win = window) {
  const doc = win.document;
  const content = doc.querySelector('#content');
  const controls = doc.querySelector('#controls');
  const status = doc.querySelector('#status');
  let epoch = 0;
  let inbox;
  const node = (tag, text = '', cls = '') => {
    const el = doc.createElement(tag);
    el.textContent = text;
    el.className = cls;
    return el;
  };
  const button = (name, action, cls) => {
    const b = node('button', name, cls);
    const version = epoch;
    b.onclick = async () => {
      if (b.disabled || version !== epoch || !b.isConnected) return;
      b.disabled = true;
      try {
        await action(version);
      } catch {
        if (version === epoch) failed();
      } finally {
        b.disabled = false;
      }
    };
    return b;
  };
  function clear() {
    epoch++;
    inbox?.close();
    inbox = null;
    controls.replaceChildren();
    content.replaceChildren();
    status.textContent = '';
  }
  function failed() {
    clear();
    status.textContent = 'Couldn’t confirm the result. Refresh before trying again.';
    controls.append(button('Refresh', () => refresh()), button('Sign out', signOut));
  }
  async function signOut() {
    clear();
    const version = epoch;
    status.textContent = 'Signing out…';
    try {
      const result = await client.auth.signOut();
      if (result?.error) throw new Error();
      try { win.localStorage.setItem('create-account-change', String(Date.now())); } catch {}
      if (epoch === version) await refresh();
    } catch {
      if (epoch === version) {
        status.textContent = 'Sign-out could not be confirmed.';
        controls.append(button('Retry sign out', signOut));
      }
    }
  }
  function signIn() {
    status.textContent = 'Keep a private copy of a part from Create, Discord or a chat tool.';
    for (const [id, label] of [['github', 'GitHub'], ['google', 'Google']]) {
      if (!providers.includes(id)) continue;
      controls.append(button('Continue with ' + label, async () => {
        try { win.localStorage.setItem('create-account-change', String(Date.now())); } catch {}
        const result = await client.auth.signIn.social({ provider: id, callbackURL: win.location.origin + '/' });
        if (result?.error) throw new Error();
      }, 'primary'));
    }
    content.append(node('small', 'Team testing only. Use non-confidential sample parts.'));
  }
  function details(p, open) {
    const el = node('details');
    const size = p.kind === 'flange' ? ['Ø' + p.diameter, p.thickness]
      : [p.length, p.width, ...(p.kind === 'angle' ? [p.height] : []), p.thickness];
    const name = { angle: 'Bracket', plate: 'Plate', flange: 'Flange' }[p.kind];
    el.append(node('summary', name + ' · ' + size.join(' × ') + ' mm'));
    const fields = node('dl');
    for (const [key, value] of Object.entries(p)) {
      if (typeof value === 'number') {
        const label = key[0].toUpperCase() + key.slice(1).replaceAll('_', ' ');
        fields.append(node('dt', label), node('dd', value + (key === 'bolt_count' ? '' : ' mm')));
      }
    }
    el.append(fields);
    el.open = open;
    return el;
  }
  function picker(box, version) {
    const area = node('section');
    area.append(node('h2', 'Add a part'));
    if (box.full) {
      area.append(node('p', 'All 100 places are used. Remove a saved copy before adding another.'));
      return area;
    }
    area.append(node('p', 'Choose a .qpart to review its dimensions before saving.'));
    const input = node('input');
    input.type = 'file';
    input.accept = '.qpart';
    input.setAttribute('aria-label', 'Choose a part');
    const preview = node('div');
    let selection = 0;
    const cancel = () => {
      selection++;
      input.value = '';
      preview.replaceChildren();
      input.focus();
    };
    input.oncancel = cancel;
    input.onchange = async () => {
      const attempt = ++selection;
      preview.replaceChildren();
      const file = input.files[0];
      if (!file) return;
      try {
        if (!/\.qpart$/i.test(file.name) || file.size > 8192) throw new Error();
        const text = await file.text();
        if (version !== epoch || selection !== attempt) return;
        const pending = box.prepare(text);
        const bar = node('div', '', 'bar');
        bar.append(button('Save to my inbox', async () => {
          if (selection !== attempt) return;
          input.disabled = true;
          bar.replaceChildren(node('span', 'Saving…'));
          await pending.save();
          if (version === epoch) await refresh('Part saved.');
        }, 'primary'), button('Cancel', cancel));
        preview.append(details(pending.part, true), bar);
      } catch {
        if (version === epoch && selection === attempt) {
          preview.append(node('p', 'Choose an original .qpart file up to 8 KiB.'));
        }
      }
    };
    area.append(input, preview);
    return area;
  }
  function saved(box, item) {
    const article = node('article');
    const part = details(item.part, false);
    part.querySelector('summary').append(node('br'), node('small', 'Saved ' + new Date(item.saved_at).toLocaleString()));
    const actions = node('div', '', 'bar');
    const download = button('Download', async version => {
      const text = await box.download(item);
      if (epoch !== version) return;
      const link = node('a');
      link.download = 'create-' + item.part.kind + '-' + item.slot + '.qpart';
      link.href = 'data:application/json;charset=utf-8,' + encodeURIComponent(text);
      link.click();
    });
    const remove = button('Remove', async version => {
      if (!win.confirm('Remove this copy from your inbox? Local files will stay on your device.')) return;
      await box.remove(item);
      if (version === epoch) await refresh('Copy removed.');
    }, 'danger');
    actions.append(download, remove);
    article.append(part, actions);
    return article;
  }
  async function refresh(message = '') {
    clear();
    const version = epoch;
    status.textContent = 'Opening your inbox…';
    try {
      const box = await openInbox(client);
      if (version !== epoch) { box?.close(); return; }
      if (!box) { signIn(); return; }
      inbox = box;
      status.textContent = message || 'Review and save part dimensions in millimetres.';
      controls.append(node('strong', box.identity), button('Refresh', () => refresh()), button('Sign out', signOut));
      content.append(picker(box, version), node('h2', 'Saved parts · ' + box.items.length));
      if (!box.items.length) content.append(node('p', 'No parts saved yet.'));
      for (const item of box.items) content.append(saved(box, item));
    } catch {
      if (version === epoch) failed();
    }
  }
  win.addEventListener('pagehide', clear);
  win.addEventListener('pageshow', e => { if (e.persisted) refresh(); });
  win.addEventListener('storage', e => { if (!e.key || e.key === 'create-account-change') refresh(); });
  return refresh();
}
