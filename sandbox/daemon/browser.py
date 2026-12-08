import asyncio
from base64 import b64encode
from typing import Annotated, Literal
from uuid import UUID

from playwright.async_api import BrowserContext, Page, Playwright, TimeoutError as PlaywrightTimeout
from pydantic import AnyHttpUrl, BaseModel, Field

PROFILE = "/data/chrome-profile"
BROWSER_TIMEOUT_MS = 10_000


class NavigateArgs(BaseModel):
    url: AnyHttpUrl


class ClickArgs(BaseModel):
    selector: str = Field(min_length=1, max_length=2_000)


class TypeArgs(ClickArgs):
    text: str = Field(max_length=100_000)


class Navigate(BaseModel):
    action: Literal["goto"]
    args: NavigateArgs


class Click(BaseModel):
    action: Literal["click"]
    args: ClickArgs


class TypeText(BaseModel):
    action: Literal["type"]
    args: TypeArgs


class Inspect(BaseModel):
    action: Literal["screenshot", "extract_dom"]
    args: dict = Field(default_factory=dict)


class InspectPageArgs(BaseModel):
    run_id: UUID


class NamedTargetArgs(InspectPageArgs):
    page_url: str = Field(min_length=1, max_length=2048)
    label: str = Field(min_length=1, max_length=180)


class FillFieldArgs(NamedTargetArgs):
    text: str = Field(max_length=5_000)


class ClickNamedArgs(NamedTargetArgs):
    role: Literal["button", "link"] = "button"


class SubmitFieldArgs(FillFieldArgs):
    button: str = Field(min_length=1, max_length=180)


class InspectPage(BaseModel):
    action: Literal["inspect_page"]
    args: InspectPageArgs


class FillField(BaseModel):
    action: Literal["fill_field"]
    args: FillFieldArgs


class ClickNamed(BaseModel):
    action: Literal["click_named"]
    args: ClickNamedArgs


class SubmitField(BaseModel):
    action: Literal["submit_field"]
    args: SubmitFieldArgs


BrowserAction = Annotated[Navigate | Click | TypeText | Inspect | InspectPage | FillField | ClickNamed | SubmitField,
                          Field(discriminator="action")]


FORM_CONTROLS = r"""() => {
    const visible = element => element.getClientRects().length > 0
        && getComputedStyle(element).visibility === 'visible';
    const name = element => {
        const labelledBy = (element.getAttribute('aria-labelledby') || '').split(/\s+/)
            .map(id => document.getElementById(id)?.textContent || '').join(' ').trim();
        const labels = [...(element.labels || [])].map(label => label.textContent).join(' ');
        const text = element.matches('input[type=submit],input[type=button]') ? element.value
            : element.matches('input,textarea') ? '' : element.innerText;
        return (labelledBy || element.getAttribute('aria-label') || labels || text || element.placeholder || '')
            .replace(/\s+/g, ' ').trim().slice(0, 180);
    };
    const inputs = [...document.querySelectorAll('input, textarea')]
        .filter(element => visible(element) && !element.disabled && !element.readOnly
            && (element.matches('textarea') || ['text', 'email', 'password', 'search', 'tel', 'url', 'number'].includes(element.type)))
        .map(element => ({label: name(element), type: element.type})).filter(item => item.label).slice(0, 24);
    const controls = [...document.querySelectorAll('button, input[type=submit], input[type=button], a[href], [role=button], [role=link]')]
        .filter(element => visible(element) && !element.disabled && element.getAttribute('aria-disabled') !== 'true')
        .map(element => ({label: name(element), role: element.getAttribute('role') || (element.matches('a[href]') ? 'link' : 'button')}));
    return {
        fields: inputs,
        controls: [...controls.filter(item => item.role === 'button').slice(0, 18),
            ...controls.filter(item => item.role === 'link').slice(0, 10)].filter(item => item.label),
        text: document.body.innerText.slice(0, 5000),
    };
}"""


class Browser:
    def __init__(self, playwright: Playwright):
        self.playwright = playwright
        self.context: BrowserContext | None = None
        self.lock = asyncio.Lock()
        self.inspection: tuple[UUID, Page, str, float] | None = None

    async def start(self) -> BrowserContext:
        if self.context is None:
            context = await self.playwright.chromium.launch_persistent_context(
                PROFILE,
                headless=False,
                no_viewport=True,
                args=["--window-size=1200,740"],
                timeout=15_000,
            )
            context.set_default_timeout(BROWSER_TIMEOUT_MS)
            context.once("close", self._context_closed)
            self.context = context
        return self.context

    def _context_closed(self, context: BrowserContext) -> None:
        if self.context is context:
            self.context = None
            self.inspection = None

    async def close(self) -> None:
        if self.context is not None:
            await self.context.close()

    async def show(self):
        context = await self.start()
        page = context.pages[-1] if context.pages else await context.new_page()
        await page.bring_to_front()
        return page

    async def inspect_page(self, page: Page, run_id: UUID):
        details = await page.evaluate(FORM_CONTROLS)
        self.inspection = (run_id, page, page.url, await page.evaluate("performance.timeOrigin"))
        return {"url": page.url, "title": await page.title(), **details}

    async def submit_field(self, page: Page, field, args: SubmitFieldArgs) -> dict:
        target = page.get_by_role("button", name=args.button, exact=True).filter(visible=True)
        form = field.locator("xpath=ancestor::form[1]")
        if await form.count():
            target = target.and_(form.get_by_role("button", name=args.button, exact=True))
        elif await target.count() > 1:
            target = target.and_(page.locator("button:not(th button), input[type=submit], input[type=button]"))
        if await target.count() != 1:
            return {"ok": False, "error": "The submit name must identify one button associated with this field or one button outside the table header."}
        previous = await page.evaluate("document.body.innerText.slice(0, 8000)")
        await field.fill(args.text)
        if page.url != args.page_url or self.inspection != (
            args.run_id, page, page.url, await page.evaluate("performance.timeOrigin")
        ):
            return {"ok": False, "error": "The page changed after filling. Inspect it before doing anything else."}
        if await field.input_value() != args.text:
            return {"ok": False, "error": "The form did not keep the requested value."}
        self.inspection = None
        await target.click()
        try:
            await page.wait_for_function("(previous) => document.body.innerText.slice(0, 8000) !== previous",
                                         arg=previous, timeout=2000)
        except PlaywrightTimeout:
            pass
        return {"ok": True, "verified": True, "submitted": args.text, **await self.inspect_page(page, args.run_id)}

    async def perform(self, action: BrowserAction) -> dict:
        # The shared profile has one visible desktop, so actions run in order.
        async with self.lock:
            page = await self.show()

            if isinstance(action, Navigate):
                self.inspection = None
                await page.goto(str(action.args.url), wait_until="domcontentloaded")
                return {"url": page.url, "title": await page.title()}
            if isinstance(action, Click):
                self.inspection = None
                await page.locator(action.args.selector).click()
                return {"url": page.url}
            if isinstance(action, TypeText):
                self.inspection = None
                await page.locator(action.args.selector).fill(action.args.text)
                return {"url": page.url}
            if isinstance(action, InspectPage):
                return await self.inspect_page(page, action.args.run_id)
            if isinstance(action, (FillField, ClickNamed, SubmitField)):
                args = action.args
                inspected = (args.run_id, page, args.page_url, await page.evaluate("performance.timeOrigin"))
                if self.inspection != inspected or page.url != args.page_url:
                    return {"ok": False, "error": "The browser has changed. Inspect the current page before interacting."}
                if isinstance(action, (FillField, SubmitField)):
                    field = page.get_by_label(args.label, exact=True).or_(page.get_by_placeholder(args.label, exact=True))
                    field = field.and_(page.locator("input:not([type]), input:is([type=text], [type=email], [type=password], "
                                                  "[type=search], [type=tel], [type=url], [type=number]), textarea"))
                    field = field.filter(visible=True)
                    if await field.count() != 1:
                        return {"ok": False, "error": "The field label must identify exactly one visible text field."}
                    if isinstance(action, SubmitField):
                        if await field.get_attribute("type") == "password":
                            return {"ok": False, "error": "Use the individual controls when entering a password."}
                        return await self.submit_field(page, field, action.args)
                    await field.fill(args.text)
                    verified = await field.input_value() == args.text
                    return {"ok": verified, "url": page.url, "label": args.label, "verified": verified}
                target = page.get_by_role(action.args.role, name=args.label, exact=True).filter(visible=True)
                if await target.count() != 1:
                    return {"ok": False, "error": "The name must identify exactly one button or link."}
                self.inspection = None
                await target.click()
                return {"ok": True, "url": page.url, "label": args.label}
            if action.action == "screenshot":
                png = await page.screenshot(type="png")
                return {"url": page.url, "mime_type": "image/png", "data": b64encode(png).decode("ascii")}

            text = await page.locator("body").evaluate("body => body.innerText.slice(0, 16000)")
            return {"url": page.url, "title": await page.title(), "text": text}
