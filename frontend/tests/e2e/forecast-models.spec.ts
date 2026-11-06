import { expect, test, type Route } from "@playwright/test";

const ok = (route: Route, data: unknown) => route.fulfill({status:200,contentType:"application/json",body:JSON.stringify({success:true,data,meta:{}})});

for (const locale of ["zh", "en"] as const) {
  test(`forecast comparison preserves failures and history (${locale})`, async ({page}) => {
    await page.addInitScript(value => localStorage.setItem("goldagent.locale", value), locale);
    const catalog = ["linear","ma","exponential","naive","kronos-mini","chronos-bolt-tiny"].map(name => ({name,kind:name.includes("-")?"pretrained":"baseline",status:name === "kronos-mini"?"installed":name === "chronos-bolt-tiny"?"weights_missing":"available"}));
    let saved: any = null;
    const row = {model:"exponential",status:"completed",metrics:{mae:1.2,rmse:1.5,direction_accuracy:.5},predicted_prices:[526,527],elapsed_ms:5};
    await page.route("**/api/v1/**", route => {
      const path = new URL(route.request().url()).pathname;
      if(path.endsWith("/forecasts/models")) return ok(route,catalog);
      if(path.endsWith("/forecasts") && route.request().method() === "POST") {
        expect(route.request().postDataJSON()).toMatchObject({compare:true,horizon:5,model:"exponential"});
        saved = {id:"comparison-1",created_at:"2026-01-01T00:00:00Z",request:{model:"exponential",horizon:5},current_price:525,predicted_prices:[526,527],metadata:{source:"synthetic comparison",source_type:"simulation",currency:"CNY/g"},metrics:{...row.metrics,sample_count:8,min_train:256},comparison:{horizon:5,lookback:256,sample_count:8,rows:[row,{...row,model:"kronos-mini"},{model:"chronos-bolt-tiny",status:"failed",metrics:null,error_code:"FORECAST_MODEL_UNAVAILABLE",elapsed_ms:0}]},warnings:["SMALL_SAMPLE","PRETRAINING_OVERLAP_UNKNOWN"]};
        return ok(route,saved);
      }
      if(path.endsWith("/forecasts")) return ok(route,saved?[saved]:[]);
      if(path.endsWith("/forecasts/comparison-1")) return ok(route,saved);
      if(path.endsWith("/users/me")) return ok(route,{id:"fixture-user",email:"fixture@example.test",profile:null,risk_profile:null});
      return ok(route,[]);
    });
    await page.goto("/forecast");
    await expect(page.getByRole("option",{name:/Chronos-Bolt Tiny/})).toHaveJSProperty("disabled", true);
    await expect(page.getByRole("option",{name:/Kronos-mini/})).toHaveJSProperty("disabled", false);
    const models = page.getByRole("combobox", {name:locale === "zh"?"模型":"Model",exact:true});
    await models.focus();
    await models.press("End");
    await expect(models).toHaveValue("kronos-mini");
    await models.selectOption("exponential");
    await page.getByRole("checkbox").check();
    await page.getByRole("button",{name:locale === "zh"?"运行预测":"Run forecast",exact:true}).click();
    const comparison = page.getByRole("region",{name:locale === "zh"?"模型对比":"Model comparison"});
    await expect(comparison).toContainText("1.20");
    await expect(comparison).toContainText(locale === "zh"?"尚未启用或安装完成":"not enabled or installed");
    await expect(page.locator("main")).toContainText(locale === "zh"?"不能视为严格的样本外检验":"not a strict out-of-sample test");
    await expect(page.locator("main")).not.toContainText("FORECAST_MODEL_UNAVAILABLE");
    await page.reload();
    await expect(comparison).toContainText("1.20");
    await page.setViewportSize({width:390,height:844});
    await expect(comparison).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  });
}
