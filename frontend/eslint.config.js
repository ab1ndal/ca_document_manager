import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import { defineConfig, globalIgnores } from 'eslint/config'

// eslint-plugin-react is not a dependency, and core `no-undef` does not see JSX tags (ESLint 9's
// scope analysis ignores them), so a missing import such as <Badge> only failed at render time.
// This local rule is the equivalent of react/jsx-no-undef: a capitalised JSX tag (or the root of
// a member tag, e.g. <Foo.Bar>) must resolve to a variable in scope.
const jsxNoUndef = {
  meta: { type: 'problem', schema: [], messages: { undef: "'{{name}}' is not defined." } },
  create(context) {
    const sourceCode = context.sourceCode
    return {
      JSXOpeningElement(node) {
        let id = node.name
        while (id.type === 'JSXMemberExpression') id = id.object
        if (id.type !== 'JSXIdentifier' || !/^[A-Z]/.test(id.name)) return
        for (let scope = sourceCode.getScope(node); scope; scope = scope.upper) {
          if (scope.set.has(id.name)) return
        }
        context.report({ node: id, messageId: 'undef', data: { name: id.name } })
      },
    }
  },
}

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{js,jsx}'],
    extends: [
      js.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    plugins: { local: { rules: { 'jsx-no-undef': jsxNoUndef } } },
    languageOptions: {
      ecmaVersion: 2020,
      globals: { ...globals.browser, __BUILD_ID__: 'readonly' },
      parserOptions: {
        ecmaVersion: 'latest',
        ecmaFeatures: { jsx: true },
        sourceType: 'module',
      },
    },
    rules: {
      'no-unused-vars': ['error', { varsIgnorePattern: '^[A-Z_]' }],
      'local/jsx-no-undef': 'error',
    },
  },
  {
    // shadcn/ui components export variant helpers (e.g. buttonVariants)
    // alongside the component, which is expected for this library.
    files: ['src/components/ui/**/*.{js,jsx}'],
    rules: {
      'react-refresh/only-export-components': 'off',
    },
  },
])
