// SPDX-License-Identifier: AGPL-3.0-only
import vue from 'eslint-plugin-vue'
import ts from 'typescript-eslint'
export default [
  { ignores: ['out/**', 'src/api/schema.d.ts', 'src/app/icons.ts'] },
  ...vue.configs['flat/essential'],
  { files: ['**/*.ts'], languageOptions: { parser: ts.parser, parserOptions: { sourceType: 'module' } }, plugins: { '@typescript-eslint': ts.plugin }, rules: { '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }] } },
  { files: ['**/*.vue'], languageOptions: { parserOptions: { parser: ts.parser } }, rules: { 'vue/multi-word-component-names': 'off' } },
]
