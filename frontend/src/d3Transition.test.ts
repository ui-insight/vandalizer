import { describe, expect, it } from 'vitest'
import main from './main.tsx?raw'
import pkg from '../package.json'

// #1230: d3 marks itself side-effect free, so a production build drops
// d3-transition, which adds .transition() and .interrupt() to selections as a
// side effect. The workspace tutorials then failed with "e.interrupt is not a
// function". The app entry imports it directly, and it is a direct dependency.
describe('d3-transition in the production bundle', () => {
  it('is imported by the app entry', () => {
    expect(main).toMatch(/^import 'd3-transition'$/m)
  })

  it('is a direct dependency, not only one through d3', () => {
    expect((pkg.dependencies as Record<string, string>)['d3-transition']).toBeTruthy()
  })
})
