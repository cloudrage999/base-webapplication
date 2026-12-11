// Lint gate (tools-usage review #10): only the rules that catch crashes, not style. rules-of-hooks is an ERROR because a hook called
// outside a component (or conditionally) is exactly what broke Design Scenarios (React #321) and the replay pane.
import tseslint from 'typescript-eslint'
import hooks from 'eslint-plugin-react-hooks'

export default tseslint.config(
  { ignores: ['dist', 'node_modules', 'scripts'] },
  {
    files: ['src/**/*.{ts,tsx}'],
    languageOptions: { parser: tseslint.parser },
    plugins: { 'react-hooks': hooks, '@typescript-eslint': tseslint.plugin },
    linterOptions: { reportUnusedDisableDirectives: 'off' },
    rules: {
      'react-hooks/rules-of-hooks': 'error',
      // browser pop-ups look foreign: use confirmDialog / promptDialog / alertDialog from store/confirm.ts
      'no-alert': 'error',
      'react-hooks/exhaustive-deps': 'off',
      '@typescript-eslint/no-explicit-any': 'off',
      '@typescript-eslint/no-use-before-define': 'off',
    },
  },
)
