import { createClient } from '@neon/neon-js';
import { mount } from './view.mjs';

async function start() {
  const response = await fetch('/settings.json', { cache: 'no-store' });
  if (!response.ok) throw new Error();
  const settings = await response.json();
  const client = createClient({
    auth: { url: settings.auth },
    dataApi: { url: settings.data },
  });
  await mount(client, settings.providers);
}

start().catch(() => {
  document.getElementById('status').textContent = 'Couldn’t open Projects. Check the preview configuration.';
});
