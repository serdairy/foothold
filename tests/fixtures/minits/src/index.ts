/**
 * Public entry point of the miniature TypeScript fixture.
 */
import { engine } from './core/engine.js';
import type { Options } from './core/types.js';

export function start(options: Options): string {
  return engine(options);
}
export const VERSION = '1.0.0';
