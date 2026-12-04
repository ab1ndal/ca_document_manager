import React from "react";
import { Loader2 } from "lucide-react";
import { MicrosoftMark, NyaLogo } from "@/components/BrandMark";

/**
 * Sign-in: one ruled block on a quiet ground, laid out like a drawing's title block - the firm
 * on the top row, the tool and its one action below. The only call is Microsoft sign-in.
 */
function LoginPage({ onLogin, loading, error }) {
  return (
    <main className="flex min-h-dvh w-full items-center justify-center bg-nya-ground px-4 py-10 text-slate-900 selection:bg-nya-wash selection:text-nya-ink sm:px-6">
      <section
        aria-labelledby="login-title"
        className="w-full max-w-[25rem] border border-nya-rule border-t-4 border-t-nya bg-white shadow-[0_1px_2px_rgb(20_40_20/0.05),0_12px_32px_-16px_rgb(20_40_20/0.18)]"
      >
        <div className="flex items-center gap-3 border-b border-nya-rule px-6 py-4 sm:px-8">
          <NyaLogo className="h-9" />
          <p className="text-sm font-semibold leading-tight text-slate-800">Nabih Youssef Associates</p>
        </div>

        <div className="px-6 pb-8 pt-7 sm:px-8">
          <h1 id="login-title" className="text-[1.625rem] font-semibold leading-tight tracking-tight text-balance">
            CA Document Manager
          </h1>
          <p className="mt-2 text-[0.9375rem] leading-relaxed text-pretty text-slate-600">
            Review and export RFIs from Autodesk Construction Cloud, project by project.
          </p>

          {error ? (
            <div role="alert" className="mt-6 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
              {error}
            </div>
          ) : null}

          <button
            type="button"
            onClick={onLogin}
            disabled={loading}
            aria-busy={loading || undefined}
            className="mt-7 inline-flex h-11 w-full items-center rounded-md justify-center gap-3 bg-nya-ink px-5 text-[0.9375rem] font-semibold text-white transition-colors duration-150 hover:bg-nya-ink-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-nya-ink disabled:cursor-wait disabled:opacity-80 motion-reduce:transition-none"
          >
            {loading ? (
              <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
            ) : (
              <MicrosoftMark />
            )}
            {loading ? "Signing in…" : "Sign in with Microsoft"}
          </button>
          <p className="mt-3 text-center text-sm text-slate-600">Use your NYA work account.</p>
        </div>
      </section>
    </main>
  );
}

export default LoginPage;
