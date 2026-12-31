import { useForm } from "react-hook-form";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { Loader2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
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
import {
  useForgotPasswordMutation,
  useGetAuthConfigQuery,
} from "@/entities/session";

export const ForgotPasswordPage = () => {
  const { t } = useTranslation();
  const [sentTo, setSentTo] = useState<string | null>(null);
  const { data: authConfig, isLoading: isConfigLoading } =
    useGetAuthConfigQuery();
  const [forgotPassword, { isLoading }] = useForgotPasswordMutation();

  const formSchema = z.object({
    email: z.string().email({ message: t("auth.emailValidation") }),
  });

  const form = useForm<z.infer<typeof formSchema>>({
    resolver: zodResolver(formSchema),
    defaultValues: { email: "" },
  });

  const handleSubmit = async (values: z.infer<typeof formSchema>) => {
    try {
      await forgotPassword(values).unwrap();
      setSentTo(values.email);
    } catch (error) {
      const status = (error as { status?: number })?.status;
      toast.error(
        status === 429
          ? t("auth.recovery.tooManyAttempts")
          : t("auth.recovery.requestError")
      );
    }
  };

  const backToLogin = (
    <Link
      to="/auth/login"
      className="text-sm font-medium text-primary hover:underline underline-offset-4"
    >
      {t("auth.recovery.backToLogin")}
    </Link>
  );

  if (!isConfigLoading && !authConfig?.passwordResetEnabled) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-bold tracking-tight text-foreground">
          {t("auth.recovery.title")}
        </h1>
        <p className="text-sm text-muted-foreground">
          {t("auth.recovery.unavailable")}
        </p>
        {backToLogin}
      </div>
    );
  }

  if (sentTo) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-bold tracking-tight text-foreground">
          {t("auth.recovery.sentTitle")}
        </h1>
        <p className="text-sm text-muted-foreground">
          {t("auth.recovery.sentDescription", { email: sentTo })}
        </p>
        {backToLogin}
      </div>
    );
  }

  return (
    <div>
      <div className="flex flex-col space-y-1 mb-6">
        <h1 className="text-2xl font-bold tracking-tight text-foreground">
          {t("auth.recovery.title")}
        </h1>
        <p className="text-sm text-muted-foreground">
          {t("auth.recovery.description")}
        </p>
      </div>

      <Form {...form}>
        <form onSubmit={form.handleSubmit(handleSubmit)} className="space-y-4">
          <FormField
            control={form.control}
            name="email"
            render={({ field }) => (
              <FormItem>
                <FormLabel className="text-foreground">
                  {t("auth.email")}
                </FormLabel>
                <FormControl>
                  <Input
                    type="email"
                    autoComplete="email"
                    placeholder={t("auth.emailPlaceholder")}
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
            {t("auth.recovery.send")}
          </Button>
        </form>
      </Form>

      <div className="mt-6 text-center">{backToLogin}</div>
    </div>
  );
};
