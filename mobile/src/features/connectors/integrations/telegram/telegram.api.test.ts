import { saveToken } from '@/lib/api';
import { API_URL } from '@/lib/config';
import { GARBAGE_BODIES, mockApi } from '@/test/apiMock';

import { dialogPhotoSource, telegramApi } from './telegram.api';

const api = mockApi();
const BASE = '/api/v1/connectors/telegram';

describe('telegramApi', () => {
  it('dialogs: passes limit, and q only when set', async () => {
    api.getData([{ id: '1' }]);
    await expect(telegramApi.dialogs({ limit: 50 })).resolves.toEqual([{ id: '1' }]);
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/dialogs`, { params: { limit: 50 } });
    await telegramApi.dialogs({ limit: 20, q: 'ali' });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/dialogs`, { params: { limit: 20, q: 'ali' } });
    await telegramApi.dialogs({ limit: 20, q: '' });
    expect(api.get).toHaveBeenLastCalledWith(`${BASE}/dialogs`, { params: { limit: 20 } });
  });

  it.each(GARBAGE_BODIES)('dialogs/messages normalise %p to []', async (body) => {
    api.getData(body);
    await expect(telegramApi.dialogs({ limit: 10 })).resolves.toEqual([]);
    api.getData(body);
    await expect(telegramApi.messages('1', { limit: 10 })).resolves.toEqual([]);
  });

  it('messages: encodes the chat id and passes paging params', async () => {
    await telegramApi.messages('-100/5', { limit: 30, offset_id: 77 });
    expect(api.get).toHaveBeenCalledWith(`${BASE}/dialogs/-100%2F5/messages`, {
      params: { limit: 30, offset_id: 77 },
    });
  });

  it('send / markRead POST to the dialog', async () => {
    api.postData({ id: 9, text: 'hi' });
    await expect(telegramApi.send('42', 'hi')).resolves.toEqual({ id: 9, text: 'hi' });
    expect(api.post).toHaveBeenCalledWith(`${BASE}/dialogs/42/messages`, { text: 'hi' });
    await telegramApi.markRead('42');
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/dialogs/42/read`);
  });

  it('sign-in flow posts phone, code and password', async () => {
    api.postData({ phone_code_hash: 'h' });
    await expect(telegramApi.sendCode('+998901234567')).resolves.toEqual({ phone_code_hash: 'h' });
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/send-code`, { phone: '+998901234567' });

    api.postData({ status: 'password_required' });
    const body = { phone: '+998901234567', code: '12345', phone_code_hash: 'h' };
    await expect(telegramApi.signIn(body)).resolves.toEqual({ status: 'password_required' });
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/sign-in`, body);

    await telegramApi.password('secret');
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/password`, { password: 'secret' });

    await telegramApi.logout();
    expect(api.post).toHaveBeenLastCalledWith(`${BASE}/logout`);
  });

  it('dialogPhotoSource builds an authorised image source', async () => {
    await saveToken('tok');
    expect(dialogPhotoSource('a b')).toEqual({
      uri: `${API_URL}${BASE}/dialogs/a%20b/photo`,
      headers: { Authorization: 'Bearer tok' },
    });
    await saveToken(null);
    expect(dialogPhotoSource('1').headers.Authorization).toBe('Bearer ');
  });
});
