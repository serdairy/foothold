export async function load(): Promise<unknown> {
  const mod = await import('./core/engine.js');
  return mod;
}
