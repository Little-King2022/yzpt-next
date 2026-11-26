import { config } from 'zod'

// Configure Zod before any renderer dependency constructs schemas.
// Electron's renderer CSP forbids dynamic JavaScript compilation.
config({ jitless: true })
