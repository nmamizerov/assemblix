import { useForm } from "react-hook-form";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { Loader2 } from "lucide-react";
import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useDispatch } from "react-redux";
import { toast } from "sonner";

import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/shared/ui/form";
import { logout, useResetPasswordMutation } from "@/entities/session";

const MIN_PASSWORD_LENGTH = 8;

// The token travels in the URL fragment, which browsers never send to a server.
const readToken = (hash: string) =>
  new URLSearchParams(hash.replace(/^#/, "")).get("token") ?? "";

export const ResetPasswordPage = () => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const dispatch = useDispatch();
  const { hash } = useLocation();
  const token = readToken(hash);
  const [isLinkInvalid, setIsLinkInvalid] = useState(!token);
  const [resetPassword, { isLoading }] = useResetPasswordMutation();

  const formSchema = z
    .object({
      newPassword: z.string().min(MIN_PASSWORD_LENGTH, {
        message: t("settings.password.minLength", {
          count: MIN_PASSWORD_LENGTH,
        }),
      }),
      confirmPassword: z.string(),
    })
    .refine((values) => values.newPassword === values.confirmPassword, {
      message: t("settings.password.mismatch"),
      path: ["confirmPassword"],
    });

  const form = useForm<z.infer<typeof formSchema>>({
    resolver: zodResolver(formSchema),
    defaultValues: { newPassword: "", confirmPassword: "" },
  });

  const handleSubmit = async (values: z.infer<typeof formSchema>) => {
    try {
      await resetPassword({ token, newPassword: values.newPassword }).unwrap();
      // Every earlier session is over, including one open in this browser.
      dispatch(logout());
      toast.success(t("auth.recovery.resetSuccess"));
      navigate("/auth/login");
    } catch (error) {
      const status = (error as { status?: number })?.status;
      if (status === 400 || status === 404) {
        setIsLinkInvalid(true);
        return;
      }
      toast.error(
        status === 429
          ? t("auth.recovery.tooManyAttempts")
          : t("auth.recovery.resetError")
      );
    }
  };

  if (isLinkInvalid) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-bold tracking-tight text-foreground">
          {t("auth.recovery.invalidLinkTitle")}
        </h1>
        <p className="text-sm text-muted-foreground">
          {t("auth.recovery.invalidLinkDescription")}
        </p>
        <Link
          to="/auth/forgot-password"
          className="text-sm font-medium text-primary hover:underline underline-offset-4"
        >
          {t("auth.recovery.requestNewLink")}
        </Link>
      </div>
    );
  }

  return (
    <div>
      <div className="flex flex-col space-y-1 mb-6">
        <h1 className="text-2xl font-bold tracking-tight text-foreground">
          {t("auth.recovery.newPasswordTitle")}
        </h1>
        <p className="text-sm text-muted-foreground">
          {t("auth.recovery.newPasswordDescription")}
        </p>
      </div>

      <Form {...form}>
        <form onSubmit={form.handleSubmit(handleSubmit)} className="space-y-4">
          <FormField
            control={form.control}
            name="newPassword"
            render={({ field }) => (
              <FormItem>
                <FormLabel className="text-foreground">
                  {t("settings.password.new")}
                </FormLabel>
                <FormControl>
                  <Input
                    type="password"
                    autoComplete="new-password"
                    {...field}
                    className="h-11 bg-input/50 focus:bg-background transition-colors"
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
          <FormField
            control={form.control}
            name="confirmPassword"
            render={({ field }) => (
              <FormItem>
                <FormLabel className="text-foreground">
                  {t("settings.password.confirm")}
                </FormLabel>
                <FormControl>
                  <Input
                    type="password"
                    autoComplete="new-password"
                    {...field}
                    className="h-11 bg-input/50 focus:bg-background transition-colors"
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
          <Button type="submit" disabled={isLoading} className="w-full h-11">
            {isLoading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {t("auth.recovery.savePassword")}
          </Button>
        </form>
      </Form>
    </div>
  );
};
