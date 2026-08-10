import { start } from '../src/index.js';

test('starts', () => {
  expect(start({ name: 'x' })).toBe('X');
});
