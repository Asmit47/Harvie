import { auth } from '@clerk/nextjs/server';

const isProduction = process.env.NODE_ENV === 'production';
const backendUrl = process.env.HARVIE_API_URL || (isProduction ? '' : 'http://localhost:8000');
const proxySecret = process.env.HARVIE_API_PROXY_SECRET;

async function forward(request: Request, context: { params: Promise<{ path: string[] }> }) {
  if (!backendUrl) {
    return Response.json(
      { detail: 'HARVIE_API_URL is required in production but is not configured.' },
      { status: 500 },
    );
  }
  const { userId } = await auth();
  if (!userId) {
    return Response.json({ detail: 'Authentication required.' }, { status: 401 });
  }

  if (!proxySecret) {
    return Response.json(
      { detail: 'HARVIE_API_PROXY_SECRET is not configured.' },
      { status: 503 },
    );
  }

  const { path } = await context.params;
  const sourceUrl = new URL(request.url);
  const targetUrl = new URL(`${backendUrl.replace(/\/$/, '')}/${path.join('/')}`);
  targetUrl.search = sourceUrl.search;

  const headers = new Headers();
  const contentType = request.headers.get('content-type');
  if (contentType) headers.set('content-type', contentType);
  headers.set('x-harvie-user-id', userId);
  headers.set('x-harvie-proxy-secret', proxySecret);

  const response = await fetch(targetUrl, {
    method: request.method,
    headers,
    body: ['GET', 'HEAD'].includes(request.method) ? undefined : await request.arrayBuffer(),
    cache: 'no-store',
  });

  const responseHeaders = new Headers({ 'content-type': response.headers.get('content-type') || 'application/json' });
  const cacheControl = response.headers.get('cache-control');
  if (cacheControl) responseHeaders.set('cache-control', cacheControl);
  return new Response(response.body, {
    status: response.status,
    headers: responseHeaders,
  });
}

export const GET = forward;
export const PUT = forward;
export const POST = forward;
export const PATCH = forward;
export const DELETE = forward;
