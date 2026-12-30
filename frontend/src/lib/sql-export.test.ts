import { expect, test } from 'vitest';
import { readRecordCount, sqlFileName } from './sql-export';

const file = (text: string) => new Response(text).blob();

test.each([
  ['-- CrashMap Data Import\n-- Mode: Bicyclist\n-- Generated: 2026-01-31\n-- Records: 1234\n', 1234],
  ['-- Records: 0\r\n', 0],
  ['-- CrashMap Data Import\n', null],
])('readRecordCount(%j)', async (text, count) => {
  expect(await readRecordCount(await file(text))).toBe(count);
});

test('readRecordCount gives null when the file cannot be read', async () => {
  const unreadable = await file('-- Records: 1\n');
  unreadable.slice = () => {
    throw new Error('unreadable');
  };
  expect(await readRecordCount(unreadable)).toBeNull();
});

test('sqlFileName', () => {
  expect(sqlFileName({ mode: 'Pedestrian', startDate: '2026-01-01', endDate: '2026-01-31' }))
    .toBe('crashmap_pedestrian_20260101_20260131.sql');
});
