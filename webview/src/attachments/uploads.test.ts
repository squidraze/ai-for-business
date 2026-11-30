import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PickedFile } from '@/bridge/protocol';
import { installNativeHost } from '@/test/bridge';

// The composer's attachment list is a module-level store: fresh copy per test.
type Uploads = typeof import('./uploads');
let uploads: Uploads;
let host: ReturnType<typeof installNativeHost>;

beforeEach(async () => {
  vi.resetModules();
  const bridge = await import('@/bridge/bridge');
  host = installNativeHost(bridge);
  uploads = await import('./uploads');
});

afterEach(() => {
  vi.useRealTimers();
});

const picked = (id: string, overrides: Partial<PickedFile> = {}): PickedFile => ({
  id,
  dataUri: 'data:image/png;base64,AAAA',
  name: `${id}.png`,
  type: 'image/png',
  size: 1000,
  ...overrides,
});

async function snapshot() {
  const { renderHook } = await import('@testing-library/react');
  return renderHook(() => ({
    list: uploads.usePendingAttachments(),
    ready: uploads.useAttachmentsReady(),
  }));
}

describe('native picked files', () => {
  it('registers a chip and asks the host to upload it', async () => {
    uploads.addPickedFiles([picked('p1')]);

    expect(host.messages('attachment.upload')).toEqual([{ id: 'p1' }]);
    const { result } = await snapshot();
    expect(result.current.list).toMatchObject([
      { id: 'p1', status: 'uploading', kind: 'image', previewUrl: 'data:image/png;base64,AAAA' },
    ]);
    expect(result.current.ready).toBe(false);
  });

  it('marks the chip uploaded when the host answers, and the send gate opens', async () => {
    const { result } = await snapshot();
    const { act } = await import('@testing-library/react');
    act(() => uploads.addPickedFiles([picked('p1')]));
    act(() => host.deliver({ type: 'attachment.uploaded', payload: { id: 'p1', uuid: 'srv-1' } }));

    expect(result.current.list[0]).toMatchObject({ status: 'uploaded', uuid: 'srv-1' });
    expect(result.current.ready).toBe(true);
  });

  it('shows the host error on failure and retries with a new upload request', async () => {
    const { result } = await snapshot();
    const { act } = await import('@testing-library/react');
    act(() => uploads.addPickedFiles([picked('p1')]));
    act(() => host.deliver({ type: 'attachment.uploaded', payload: { id: 'p1', error: 'Too big for S3' } }));
    expect(result.current.list[0]).toMatchObject({ status: 'error', error: 'Too big for S3' });

    act(() => uploads.retryFailedAttachments());
    expect(result.current.list[0].status).toBe('uploading');
    expect(host.messages('attachment.upload')).toHaveLength(2);
  });

  it('fails a chip whose upload never answers', async () => {
    vi.useFakeTimers();
    uploads.addPickedFiles([picked('p1')]);
    vi.advanceTimersByTime(120_000);

    const { result } = await snapshot();
    expect(result.current.list[0].status).toBe('error');
  });

  it('ignores an answer for an unknown id', async () => {
    uploads.addPickedFiles([picked('p1')]);
    expect(() =>
      host.deliver({ type: 'attachment.uploaded', payload: { id: 'stranger', uuid: 'x' } }),
    ).not.toThrow();
    const { result } = await snapshot();
    expect(result.current.list[0].status).toBe('uploading');
  });

  it('has no preview for a non-image or an empty data URI', async () => {
    uploads.addPickedFiles([
      picked('doc', { type: 'application/pdf', name: 'a.pdf' }),
      picked('img', { dataUri: '' }),
      picked('typeless', { type: '' }),
    ]);
    const { result } = await snapshot();
    expect(result.current.list.map((a) => a.previewUrl)).toEqual([null, null, null]);
    expect(result.current.list[2].contentType).toBe('application/octet-stream');
  });

  it('refuses oversized files and releases them back to the host', async () => {
    const errors: string[] = [];
    uploads.onUploadError((message) => errors.push(message));

    uploads.addPickedFiles([picked('small'), picked('huge', { size: 21 * 1024 * 1024 })]);

    expect(host.messages('attachment.release')).toEqual([{ id: 'huge' }]);
    expect(host.messages('attachment.upload')).toEqual([{ id: 'small' }]);
    expect(errors).toHaveLength(1);
  });

  it('caps the composer at 20 attachments', async () => {
    const errors: string[] = [];
    uploads.onUploadError((message) => errors.push(message));
    uploads.addPickedFiles(Array.from({ length: 22 }, (_, i) => picked(`p${i}`)));

    expect(host.messages('attachment.upload')).toHaveLength(20);
    expect(host.messages('attachment.release')).toEqual([{ id: 'p20' }, { id: 'p21' }]);
    expect(errors).toHaveLength(1);
  });

  it('remove releases the retained file and drops a late answer', async () => {
    const { result } = await snapshot();
    const { act } = await import('@testing-library/react');
    act(() => uploads.addPickedFiles([picked('p1')]));
    act(() => uploads.removeAttachment('p1'));

    expect(host.messages('attachment.release')).toEqual([{ id: 'p1' }]);
    expect(result.current.list).toEqual([]);
    act(() => host.deliver({ type: 'attachment.uploaded', payload: { id: 'p1', uuid: 'late' } }));
    expect(result.current.list).toEqual([]);
  });
});

describe('sending', () => {
  it('outgoingAttachments then takeUploadedUuids hand over only uploaded files, once', async () => {
    uploads.addPickedFiles([picked('a'), picked('b')]);
    host.deliver({ type: 'attachment.uploaded', payload: { id: 'a', uuid: 'uuid-a' } });

    expect(uploads.outgoingAttachments()).toEqual([
      expect.objectContaining({ id: 'a', status: 'uploaded', url: 'data:image/png;base64,AAAA' }),
    ]);
    expect(uploads.takeUploadedUuids()).toEqual(['uuid-a']);
    expect(host.messages('attachment.release')).toEqual([{ id: 'a' }]);
    // Taken: never rides along twice. The one still uploading stays.
    expect(uploads.takeUploadedUuids()).toEqual([]);
    const { result } = await snapshot();
    expect(result.current.list.map((x) => x.id)).toEqual(['b']);
  });

  it('clearComposerAttachments releases everything', () => {
    uploads.addPickedFiles([picked('a'), picked('b')]);
    uploads.clearComposerAttachments();
    expect(host.messages('attachment.release')).toEqual([{ id: 'a' }, { id: 'b' }]);
  });

  it('carries the picked company while several are selected', async () => {
    const companies = await import('@/chat/companies');
    companies.initCompanies(
      [
        { uuid: 'c1', name: 'One' },
        { uuid: 'c2', name: 'Two' },
      ],
      'c2',
    );
    uploads.addPickedFiles([picked('p1')]);
    expect(host.messages('attachment.upload')).toEqual([{ id: 'p1', companyUuid: 'c2' }]);
  });
});
