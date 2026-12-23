import type { MatchRunResponse } from "./types";

// Fase 3: ya no se manda user_id desde acá. Las rutas /api/* de Next.js
// (server-side) sacan la identidad de la sesión de Supabase directamente
// de las cookies del pedido — ver web/src/lib/supabase/server.ts.

/** Sube el CV y corre todo el pipeline. Puede tardar 1-2 minutos.
 * `zonas` es opcional: los lugares donde la persona quiere trabajar. Si
 * eligió alguno, manda sobre lo que dice el CV. Cada lugar va como un campo
 * "zonas" repetido, que el backend recibe como lista. */
export async function uploadCvAndMatch(
  file: File,
  zonas: string[] = [],
): Promise<MatchRunResponse> {
  const form = new FormData();
  form.append("file", file);
  for (const z of zonas) form.append("zonas", z);

  const res = await fetch("/api/upload", { method: "POST", body: form });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(body?.error || "No pudimos procesar tu CV. Probá de nuevo en un rato.");
  }
  return res.json();
}

/** Trae la última corrida de matching guardada para el usuario actual (o
 * null si no hay sesión / todavía no subió un CV). */
export async function getLatestResults(): Promise<MatchRunResponse | null> {
  const res = await fetch("/api/results");
  if (res.status === 404) return null;
  if (!res.ok) throw new Error("No pudimos traer tus resultados.");
  return res.json();
}

/** Marca (o desmarca) una oferta como aplicada. */
export async function setApplied(jobId: string, applied: boolean): Promise<void> {
  const res = await fetch("/api/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ job_id: jobId, applied }),
  });
  if (!res.ok) throw new Error("No pudimos guardar el cambio. Probá de nuevo.");
}
