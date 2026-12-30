// Self-contained: the two packages come from the core checkout named by ORBERAD_CORE.
import { createRequire } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const core = process.env.ORBERAD_CORE;
if (!core) throw new Error('set ORBERAD_CORE to a checkout of orberad with node_modules');
const req = createRequire(path.join(core, 'package.json'));
const load = async (name) => (await import(pathToFileURL(req.resolve(name)))).default;
const js = await load('@eslint/js');
const globals = await load('globals');

const rules = {
  'no-eval': 'error',
  'no-implied-eval': 'error',
  'no-new-func': 'error',
  'no-restricted-properties': ['error', { object: 'document', property: 'write' }],
  'no-restricted-syntax': [
    'error',
    { selector: 'AssignmentExpression[left.property.name=/^(innerHTML|outerHTML)$/]' },
    { selector: "CallExpression[callee.property.name='insertAdjacentHTML']" },
  ],
  'no-unused-vars': ['error', { argsIgnorePattern: '^_' }],
};

export default [
  { ignores: ['node_modules/**', '.venv*/**', 'test-results/**'] },
  js.configs.recommended,
  {
    files: ['**/*.js', '**/*.mjs'],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: 'module',
      globals: { ...globals.browser, ...globals.audioWorklet },
    },
    rules,
  },
  {
    files: ['tests/js/**/*.mjs', 'eslint.config.mjs'],
    languageOptions: { globals: { ...globals.node } },
  },
];
