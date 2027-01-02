import { loadHistoryFiles } from '../../lib/history-data';
import type { HistoryFile } from '../../scripts/look-logic';

export async function getStaticPaths() {
  return (await loadHistoryFiles()).map((file) => ({ params: { slug: file.slug }, props: { file } }));
}

export function GET({ props }: { props: { file: HistoryFile } }) {
  return new Response(JSON.stringify(props.file), { headers: { 'content-type': 'application/json' } });
}
