import { helper } from '../util/index.js';
import type { Options } from './types.js';

export function engine(options: Options): string {
  return helper(options.name);
}
