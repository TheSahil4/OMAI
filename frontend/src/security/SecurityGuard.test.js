import { describe, expect, it } from "vitest";

import { verifyClaimsStructure } from "./SecurityGuard";

const projectId = "omai-test";
const validClaims = {
  iss: `https://securetoken.google.com/${projectId}`,
  aud: projectId,
  sub: "user-1",
  iat: 900,
  exp: 1100,
  auth_time: 800,
};

describe("verifyClaimsStructure", () => {
  it("accepts structurally valid Firebase claims", () => {
    expect(
      verifyClaimsStructure(validClaims, { projectId, nowSeconds: 1000 }),
    ).toMatchObject({ sub: "user-1" });
  });

  it("rejects expired or wrong-audience claims", () => {
    expect(() =>
      verifyClaimsStructure(
        { ...validClaims, aud: "other" },
        { projectId, nowSeconds: 1000 },
      ),
    ).toThrow();
    expect(() =>
      verifyClaimsStructure(
        { ...validClaims, exp: 800 },
        { projectId, nowSeconds: 1000 },
      ),
    ).toThrow();
  });
});
