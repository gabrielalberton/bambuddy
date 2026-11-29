import type { Plugin } from 'vite'

export function preventBrowserTranslation(): Plugin {
  return {
    name: 'bambuddy:prevent-browser-translation',
    transformIndexHtml(html) {
      if (process.env.BAMBUDDY_CUSTOM_DISABLE_BROWSER_TRANSLATION === '0') return

      // Page translators replace React's text nodes. A later render can then
      // fail with NotFoundError when it tries to insert beside a replaced node.
      return {
        html: html.replace('<html ', '<html translate="no" '),
        tags: [
          { tag: 'meta', attrs: { name: 'google', content: 'notranslate' }, injectTo: 'head' },
        ],
      }
    },
  }
}
