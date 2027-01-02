import { loadListData } from '../lib/list-data';

export async function GET() {
  const { data } = await loadListData();
  return new Response(JSON.stringify(data), { headers: { 'content-type': 'application/json' } });
}
