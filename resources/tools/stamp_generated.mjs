// SPDX-License-Identifier: AGPL-3.0-only
import { readFileSync, writeFileSync } from 'node:fs'
const path = new URL('../../apps/desktop/src/api/schema.d.ts', import.meta.url)
const source = readFileSync(path, 'utf8')
if (!source.startsWith('// SPDX-License-Identifier:'))
  writeFileSync(path, '// SPDX-License-Identifier: AGPL-3.0-only\n' + source)
