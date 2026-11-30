import { cellText, columnLetter } from './sheetColumns';

describe('columnLetter', () => {
  it.each([
    [0, 'A'],
    [1, 'B'],
    [25, 'Z'],
    [26, 'AA'],
    [27, 'AB'],
    [51, 'AZ'],
    [52, 'BA'],
    [701, 'ZZ'],
    [702, 'AAA'],
    [16383, 'XFD'], // last Excel column
  ])('%i → %s', (index, letter) => {
    expect(columnLetter(index)).toBe(letter);
  });

  it('clamps negatives and floors fractions', () => {
    expect(columnLetter(-5)).toBe('A');
    expect(columnLetter(1.9)).toBe('B');
  });
});

describe('cellText', () => {
  it('keeps strings, stringifies numbers and booleans', () => {
    expect(cellText('abc')).toBe('abc');
    expect(cellText('')).toBe('');
    expect(cellText(12.5)).toBe('12.5');
    expect(cellText(0)).toBe('0');
    expect(cellText(true)).toBe('true');
  });

  it.each([null, undefined, {}, [], [1, 2]])('shows %p as empty', (value) => {
    expect(cellText(value)).toBe('');
  });
});
