import {
  File as FileIcon,
  FileArchive,
  FileAudio,
  FileCode,
  FileSpreadsheet,
  FileText,
  FileVideo,
  Presentation,
} from 'lucide-react';
import { describe, expect, it } from 'vitest';

import { iconForAttachment, isImage } from './preview';

describe('isImage', () => {
  it('matches the image/ family case-insensitively', () => {
    expect(isImage('image/png')).toBe(true);
    expect(isImage('IMAGE/JPEG')).toBe(true);
    expect(isImage('application/pdf')).toBe(false);
    expect(isImage('')).toBe(false);
  });
});

describe('iconForAttachment', () => {
  it.each([
    ['report.xlsx', FileSpreadsheet],
    ['REPORT.CSV', FileSpreadsheet],
    ['contract.docx', FileText],
    ['deck.pptx', Presentation],
    ['backup.tar.gz', FileArchive],
    ['config.yaml', FileCode],
    ['https://cdn.example/files/data.json?sig=abc', FileCode],
  ])('resolves %s by extension', (name, icon) => {
    expect(iconForAttachment(name, 'application/octet-stream')).toBe(icon);
  });

  it('prefers the extension over the MIME type', () => {
    expect(iconForAttachment('sheet.xlsx', 'application/pdf')).toBe(FileSpreadsheet);
  });

  it.each([
    ['application/pdf', FileText],
    ['audio/mpeg', FileAudio],
    ['video/mp4', FileVideo],
    ['text/plain', FileText],
    ['text/csv', FileSpreadsheet],
    ['application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', FileSpreadsheet],
    ['application/vnd.ms-excel', FileSpreadsheet],
    ['application/vnd.ms-powerpoint', Presentation],
    ['application/msword', FileText],
    ['application/zip', FileArchive],
    ['application/x-7z-compressed', FileArchive],
    ['application/json', FileCode],
    ['application/javascript', FileCode],
    ['application/octet-stream', FileIcon],
  ])('falls back to the MIME family for %s', (mime, icon) => {
    expect(iconForAttachment('noextension', mime)).toBe(icon);
  });

  it('ignores a dot-file with no real extension', () => {
    expect(iconForAttachment('.env', 'application/octet-stream')).toBe(FileIcon);
  });
});
