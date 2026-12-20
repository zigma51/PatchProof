const prefix = '/api';

export async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(prefix + path, { ...options, headers: { 'Content-Type': 'application/json', ...options?.headers } });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

export async function downloadPatch(id: string) {
  const response = await fetch(`${prefix}/runs/${id}/patch`);
  if (!response.ok) throw new Error((await response.json()).detail || 'Patch export failed');
  const url = URL.createObjectURL(await response.blob());
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `patchproof-${id}.patch`;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
