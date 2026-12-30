import process from 'node:process';
// Run only inside the pinned image. Start the upstream HTTP app without its
// background schedulers, using a fresh database, one local model and no real keys.
import { randomBytes } from 'node:crypto';
import { loadConfig } from './server/dist/lib/config.js';
import { initDb, setSetting } from './server/dist/db/index.js';
import { applyDeclarativeConfigFromEnv } from './server/dist/services/declarative-config.js';
import { createApp } from './server/dist/app.js';

const config = loadConfig();
initDb(config.dbPath);
process.env.FREEAPI_CONFIG_JSON = JSON.stringify({
  admin: { email: 'fixture@example.com', password: randomBytes(32).toString('hex') },
  customProviders: [{
    baseUrl: 'http://127.0.0.1:3101/v1',
    models: [{ model: 'procura-synthetic-v1', fallbackEnabled: false }],
  }],
});
const result = applyDeclarativeConfigFromEnv();
if (result.customModels !== 1 || !result.admin || result.warnings.length) {
  throw Error('Sandbox setup failed');
}
setSetting('unified_api_key', process.env.FREELLMAPI_API_KEY);
createApp(config).listen(3001, '127.0.0.1');
