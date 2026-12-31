import { useForm } from "react-hook-form";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { Loader2 } from "lucide-react";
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
import { useChangePasswordMutation, useMeQuery } from "../api/auth.api";

const MIN_PASSWORD_LENGTH = 8;

export const ChangePasswordForm = () => {
  const { t } = useTranslation();
  const { data: user } = useMeQuery();
  const [changePassword, { isLoading }] = useChangePasswordMutation();

  const formSchema = z
    .object({
      currentPassword: z
        .string()
        .min(1, { message: t("settings.password.currentRequired") }),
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
    })
    .refine((values) => values.newPassword !== values.currentPassword, {
      message: t("settings.password.sameAsCurrent"),
      path: ["newPassword"],
    });

  const form = useForm<z.infer<typeof formSchema>>({
    resolver: zodResolver(formSchema),
    defaultValues: {
      currentPassword: "",
      newPassword: "",
      confirmPassword: "",
    },
  });

  const handleSubmit = async (values: z.infer<typeof formSchema>) => {
    try {
      await changePassword({
        currentPassword: values.currentPassword,
        newPassword: values.newPassword,
      }).unwrap();
      form.reset();
      toast.success(t("settings.password.success"), {
        description: t("settings.password.successDescription"),
      });
    } catch (error) {
      const status = (error as { status?: number })?.status;
      if (status === 400) {
        form.setError("currentPassword", {
          message: t("settings.password.wrongCurrent"),
        });
        return;
      }
      toast.error(
        status === 429
          ? t("settings.password.tooManyAttempts")
          : t("settings.password.error")
      );
    }
  };

  // Accounts that sign in through an external provider have no password here.
  if (user?.authProvider) {
    return (
      <p className="text-sm text-muted-foreground">
        {t("settings.password.externalAccount")}
      </p>
    );
  }

  return (
    <Form {...form}>
      <form
        onSubmit={form.handleSubmit(handleSubmit)}
        className="space-y-4 max-w-sm"
      >
        <FormField
          control={form.control}
          name="currentPassword"
          render={({ field }) => (
            <FormItem>
              <FormLabel>{t("settings.password.current")}</FormLabel>
              <FormControl>
                <Input
                  type="password"
                  autoComplete="current-password"
                  {...field}
                />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />
        <FormField
          control={form.control}
          name="newPassword"
          render={({ field }) => (
            <FormItem>
              <FormLabel>{t("settings.password.new")}</FormLabel>
              <FormControl>
                <Input type="password" autoComplete="new-password" {...field} />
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
              <FormLabel>{t("settings.password.confirm")}</FormLabel>
              <FormControl>
                <Input type="password" autoComplete="new-password" {...field} />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />
        <Button type="submit" disabled={isLoading}>
          {isLoading && <Loader2 className="w-4 h-4 animate-spin" />}
          {t("settings.password.submit")}
        </Button>
      </form>
    </Form>
  );
};
