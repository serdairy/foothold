import React from 'react';
import { start } from './index.js';

export default function App() {
  return React.createElement('div', null, start({ name: 'a' }));
}
