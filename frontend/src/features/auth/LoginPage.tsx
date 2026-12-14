import { type FormEvent, useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import {
  formatAuthApiError,
  sanitizeNextPath,
  sanitizePostAuthRedirect,
  validateEmailInput,
  validateLoginPassword,
} from "@/features/auth/validation";
import { useAuthQuery, useLoginMutation } from "@/shared/api/auth";
import { Button } from "@/shared/ui/Button";

export function LoginPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const rawNext = searchParams.get("next");
  const redirectTarget = sanitizePostAuthRedirect(rawNext);
  const safeNextForLink = sanitizeNextPath(rawNext);

  const { data: currentUser, isLoading: isAuthLoading } = useAuthQuery();
  const loginMutation = useLoginMutation();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  useEffect(() => {
    return () => {
      setPassword("");
    };
  }, []);

  if (!isAuthLoading && currentUser) {
    return <Navigate to={redirectTarget} replace />;
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setValidationError(null);
    loginMutation.reset();

    const emailError = validateEmailInput(email);
    if (emailError) {
      setValidationError(emailError);
      return;
    }

    const passwordError = validateLoginPassword(password);
    if (passwordError) {
      setValidationError(passwordError);
      return;
    }

    try {
      await loginMutation.mutateAsync({
        email: email.trim().toLowerCase(),
        password,
      });
      setPassword("");
      navigate(redirectTarget, { replace: true });
    } catch {
      // Handled by loginMutation.error alert banner.
    }
  }

  const errorMessage =
    validationError ?? (loginMutation.isError ? formatAuthApiError(loginMutation.error) : null);
  const registerHref =
    rawNext && safeNextForLink !== "/"
      ? `/register?next=${encodeURIComponent(safeNextForLink)}`
      : "/register";

  return (
    <section className="mx-auto max-w-md py-6">
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-6 shadow-sm">
        <div className="mb-6 space-y-1">
          <h1 className="text-2xl font-bold tracking-tight text-zinc-50">Sign in to TuneFlow</h1>
          <p className="text-sm text-zinc-400">
            Access your listener account with your email and password.
          </p>
        </div>

        {errorMessage ? (
          <div
            role="alert"
            className="mb-4 rounded-lg border border-red-900/60 bg-red-950/40 px-4 py-3 text-sm text-red-200"
          >
            {errorMessage}
          </div>
        ) : null}

        <form noValidate onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="login-email" className="block text-sm font-medium text-zinc-200">
              Email address
            </label>
            <input
              id="login-email"
              name="email"
              type="email"
              autoComplete="email"
              required
              disabled={loginMutation.isPending}
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="listener@example.com"
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="login-password" className="block text-sm font-medium text-zinc-200">
              Password
            </label>
            <input
              id="login-password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              disabled={loginMutation.isPending}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
            />
          </div>

          <Button type="submit" disabled={loginMutation.isPending} className="w-full">
            {loginMutation.isPending ? "Signing in..." : "Sign in"}
          </Button>
        </form>

        <p className="mt-5 text-center text-sm text-zinc-400">
          Don&apos;t have an account?{" "}
          <Link
            to={registerHref}
            className="font-medium text-emerald-400 hover:text-emerald-300 focus-visible:outline-none focus-visible:underline"
          >
            Create an account
          </Link>
        </p>
      </div>
    </section>
  );
}
