export default function metacognition(pi) {
  if (process.env.S2_META_REVIEW) {
    // Pi accepts fuzzy model patterns. Reject a non-exact selection before sending evidence.
    pi.on('input', (_, ctx) => {
      const selected = `${ctx.model?.provider}/${ctx.model?.id}`;
      const {defaultProvider, defaultModel} = pi.getSettings();
      const expected = process.env.S2_META_MODEL ||
        (defaultProvider && defaultModel ? `${defaultProvider}/${defaultModel}` : selected);
      if (selected !== expected || pi.getActiveTools().length) {
        console.error('Monitor model or tool selection mismatch');
        return {action: 'handled'};
      }
    });
    return;
  }
}
