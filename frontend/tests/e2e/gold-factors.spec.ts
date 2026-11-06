import { expect, test, type Route } from "@playwright/test";
const ok=(route:Route,data:unknown)=>route.fulfill({status:200,contentType:"application/json",body:JSON.stringify({success:true,data,meta:{}})});

for(const locale of ["zh","en"] as const){
  test(`gold factors disclose snapshots and preserve technical analysis (${locale})`,async({page})=>{
    await page.addInitScript(value=>localStorage.setItem("goldagent.locale",value),locale);
    await page.route("**/api/v1/**",route=>{
      const path=new URL(route.request().url()).pathname;
      if(path.endsWith("/market/history"))return ok(route,{points:[{timestamp:"2026-10-28T00:00:00Z",open:520,high:530,low:510,close:525,volume:1000}],metadata:{source:"synthetic"}});
      if(path.endsWith("/market/indicators"))return ok(route,{timestamp:"2026-10-28T00:00:00Z",close:525,trend:"uptrend",support:500,resistance:540,metadata:{source:"synthetic",source_type:"simulation",is_derived:false,retrieved_at:"2026-10-29T00:00:00Z"}});
      if(path.endsWith("/market/factors"))return ok(route,{status:"partial",as_of:"2026-10-29T00:00:00Z",factors:[{name:"real_yield",status:"available",value:2.1,observation_date:"2026-10-28T00:00:00Z",available_at:"2026-10-29T00:00:00Z",metadata:{availability_mode:"snapshot_only",unit:"percent"}},{name:"broad_dollar",status:"unavailable",value:null,metadata:null},{name:"usd_cny",status:"available",value:7.2,metadata:{availability_mode:"snapshot_only",unit:"CNY/USD"}}],historical_associations:[],warnings:["LATEST_REVISIONS_NOT_HISTORICAL_VINTAGES"]});
      if(path.endsWith("/users/me"))return ok(route,{id:"fixture",email:"fixture@example.test",profile:null,risk_profile:null});
      return ok(route,[]);
    });
    await page.goto("/analysis");
    const panel=page.getByRole("region",{name:locale==="zh"?"黄金宏观因子":"Gold macro factors"});
    await expect(panel).toContainText("2.10");
    await expect(panel).toContainText(locale==="zh"?"仅当前快照":"Current snapshot only");
    await expect(panel).toContainText(locale==="zh"?"暂无资料":"Unavailable");
    await expect(panel).toContainText(locale==="zh"?"非 ICE DXY":"not ICE DXY");
    await expect(page.locator("main")).toContainText(locale==="zh"?"上升趋势":"Uptrend");
    await expect(page.locator("main")).not.toContainText(/LATEST_REVISIONS|MACRO_DATA|Traceback/);
    await page.setViewportSize({width:390,height:844});
    await expect(panel).toBeVisible();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  });
}
