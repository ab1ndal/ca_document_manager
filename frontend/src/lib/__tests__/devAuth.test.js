import { describe, it, expect } from "vitest";
import { devAuthEnabled, DEV_TOKEN, DEV_BANNER } from "../devAuth";

const dev = { DEV: true, VITE_AUTH_MODE: "dev" };

describe("devAuthEnabled", () => {
  it("is on with DEV, mode dev and a local API", () => {
    expect(devAuthEnabled(dev, "http://localhost:8000")).toBe(true);
    expect(devAuthEnabled(dev, "http://127.0.0.1:8000")).toBe(true);
    expect(devAuthEnabled(dev, "http://[::1]:8000")).toBe(true);
  });
  it("is off in a production build", () => {
    expect(devAuthEnabled({ DEV: false, VITE_AUTH_MODE: "dev" }, "http://localhost:8000")).toBe(false);
    expect(devAuthEnabled({ VITE_AUTH_MODE: "dev" }, "http://localhost:8000")).toBe(false);
  });
  it("is off unless the mode is exactly dev", () => {
    expect(devAuthEnabled({ DEV: true }, "http://localhost:8000")).toBe(false);
    expect(devAuthEnabled({ DEV: true, VITE_AUTH_MODE: "entra" }, "http://localhost:8000")).toBe(false);
  });
  it("is off for a non-local API or an invalid URL", () => {
    expect(devAuthEnabled(dev, "https://cadocmgr-api.azurewebsites.net")).toBe(false);
    expect(devAuthEnabled(dev, "http://localhost.evil.example")).toBe(false);
    expect(devAuthEnabled(dev, "not a url")).toBe(false);
    expect(devAuthEnabled(dev, "")).toBe(false);
    expect(devAuthEnabled(dev, "http://localhost@evil.com")).toBe(false);
    expect(devAuthEnabled(dev, "http://127.0.0.1.nip.io")).toBe(false);
  });
  it("exports the token and banner", () => {
    expect(DEV_TOKEN).toBe("dev-local");
    expect(DEV_BANNER).toBe("Dev sign-in — local only");
  });
});
