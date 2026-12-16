import { NextResponse } from "next/server";

export async function GET(request: Request) {
  const headers = {"Cache-Control": "no-store"};
  const token = process.env.FANTASY_API_TOKEN;
  if (!token) return NextResponse.json({detail: "Change brief unavailable"}, {status: 503, headers});
  const params = new URL(request.url).searchParams;
  const league = params.get("league"), generation = params.get("generation"), since = params.get("since");
  if (!league || league.length > 80 || !generation || generation.length > 80 || (since && !/^[a-f0-9]{64}$/.test(since)))
    return NextResponse.json({detail: "Invalid snapshot reference"}, {status: 400, headers});
  const query = new URLSearchParams({generation});
  if (since) query.set("since", since);
  try {
    const response = await fetch(`${process.env.FANTASY_API_URL || "http://api:8000"}/api/v2/personal-fantasy/leagues/${encodeURIComponent(league)}/change-brief?${query}`, {
      headers: {Authorization: `Bearer ${token}`}, cache: "no-store", signal: AbortSignal.timeout(5000),
    });
    return NextResponse.json(await response.json(), {status: response.status, headers});
  } catch { return NextResponse.json({detail: "Change brief temporarily unavailable"}, {status: 503, headers}); }
}
