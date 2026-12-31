import i18next from 'eslint-plugin-i18next'
import tseslint from 'typescript-eslint'

export default tseslint.config(...tseslint.configs.recommended, {
  files: ['src/**/*.tsx'],
  plugins: { i18next },
  // Interface text belongs in src/locales, so another language only needs another file.
  rules: { 'i18next/no-literal-string': ['error', { mode: 'jsx-only', 'jsx-attributes': { include: ['label', 'title', 'placeholder', 'alt', 'aria-label'] } }] },
})
