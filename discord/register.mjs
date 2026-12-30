import { ids } from './app.mjs';
import { command } from './parts.mjs';

export function registration(global) {
  return global ? { ...command, integration_types: [0, 1], contexts: [0, 1, 2] } : command;
}

// Only the registration process needs a bot token. POST leaves other commands intact.
export async function register(env, send = fetch) {
  const { app, guild } = ids(env);
  const token = env.DISCORD_BOT_TOKEN;
  if (!token || /\s/.test(token)) throw new Error('Missing registration token.');
  const target = 'https://discord.com/api/v10/applications/' + app
    + (guild ? '/guilds/' + guild : '') + '/commands';
  const definition = registration(!guild);
  const response = await send(target, {
    method: 'POST', redirect: 'error', signal: AbortSignal.timeout(12_000),
    headers: { Authorization: 'Bot ' + token, 'Content-Type': 'application/json' },
    body: JSON.stringify(definition),
  });
  if (!response.ok) throw new Error('Registration failed.');
  const result = await response.json();
  if (result.application_id !== app || (result.guild_id ?? undefined) !== guild || result.name !== command.name
      || (!guild && (!definition.integration_types.every(id => result.integration_types?.includes(id))
        || !definition.contexts.every(id => result.contexts?.includes(id))))) {
    throw new Error('Unexpected registration response.');
  }
}

if (import.meta.main) {
  if (process.argv[2] !== '--apply') {
    console.log(JSON.stringify(registration(process.env.DISCORD_SCOPE === 'global'), null, 2));
  } else {
    try {
      await register(process.env);
      console.log(process.env.DISCORD_SCOPE === 'global' ? 'Registered /qcam globally.' : 'Registered /qcam in the configured server.');
    } catch {
      console.error('Registration failed. Check the install settings, application ID and bot token.');
      process.exitCode = 1;
    }
  }
}
