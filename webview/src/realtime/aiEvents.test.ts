import { describe, expect, it } from 'vitest';

import { t } from '@/i18n';

import { isTerminal, parseArtifactPayload, parseDelegationArgs } from './aiEvents';

describe('parseDelegationArgs', () => {
  it('reads an object', () => {
    expect(parseDelegationArgs({ subagent_type: 'code-runner', description: 'Build the report' })).toEqual({
      subagentType: 'code-runner',
      description: 'Build the report',
    });
  });

  it('reads a JSON string', () => {
    expect(parseDelegationArgs('{"subagent_type":"x","description":"y"}')).toEqual({
      subagentType: 'x',
      description: 'y',
    });
  });

  it.each([null, undefined, 'not json', '[1,2]', 42, ['a'], { subagent_type: 3, description: null }])(
    'degrades %j to empty strings',
    (args) => {
      expect(parseDelegationArgs(args)).toEqual({ subagentType: '', description: '' });
    },
  );
});

describe('parseArtifactPayload', () => {
  const source = { where: 'test' };

  it('treats a non-JSON string as the JSX itself', () => {
    expect(parseArtifactPayload('<Card>Hi</Card>', { ...source, title: 'Sales' })).toEqual({
      title: 'Sales',
      jsx: '<Card>Hi</Card>',
    });
  });

  it('unwraps the stored { jsx, title } JSON shape', () => {
    expect(parseArtifactPayload(JSON.stringify({ jsx: '<Badge/>', title: 'Inner' }), source)).toEqual({
      title: 'Inner',
      jsx: '<Badge/>',
    });
  });

  it('lets the envelope title win over the inner one', () => {
    expect(
      parseArtifactPayload(JSON.stringify({ jsx: '<Badge/>', title: 'Inner' }), { ...source, title: 'Outer' }),
    ).toMatchObject({ title: 'Outer' });
  });

  it('carries sourceTool through when given', () => {
    expect(parseArtifactPayload('<a/>', { ...source, sourceTool: 'render_ui' })).toMatchObject({
      sourceTool: 'render_ui',
    });
    expect(parseArtifactPayload('<a/>', source)).not.toHaveProperty('sourceTool');
  });

  it.each([
    ['no payload', undefined],
    ['an empty string', ''],
    ['a number', 5],
    ['JSON without jsx', '{"html":"<b/>"}'],
    ['JSON null', 'null'],
    ['a JSON number', '12'],
  ])('yields jsx:null and the untitled fallback for %s', (_label, code) => {
    expect(parseArtifactPayload(code, source)).toEqual({ title: t('artifact.untitled'), jsx: null });
  });
});

describe('isTerminal', () => {
  it.each(['ai.run.completed', 'ai.run.cancelled', 'ai.run.error'])('%s is terminal', (type) => {
    expect(isTerminal(type)).toBe(true);
  });

  it.each(['ai.token', 'ai.action.pending', 'ai.run.resumed', ''])('%s is not', (type) => {
    expect(isTerminal(type)).toBe(false);
  });
});
