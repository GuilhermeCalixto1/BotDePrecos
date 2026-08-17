import os
import asyncio
import html  # <-- Biblioteca nativa do Python adicionada aqui
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from playwright.async_api import async_playwright

load_dotenv()
TOKEN = os.getenv("TELEGRAM_TOKEN")

# --- 1. RASPAGEM DA AMAZON ---
async def raspar_amazon(contexto, produto):
    page = await contexto.new_page()
    
    await page.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
    """)
    
    try:
        termo = produto.replace(" ", "+")
        await page.goto(f"https://www.amazon.com.br/s?k={termo}", timeout=30000)
        
        await page.wait_for_selector('div[data-component-type="s-search-result"]', timeout=15000)
        cards = await page.query_selector_all('div[data-component-type="s-search-result"]')
        
        for card in cards:
            texto_card = await card.inner_text()
            linhas = [l.strip().lower() for l in texto_card.split('\n') if l.strip()]
            
            # Pula produtos patrocinados
            eh_patrocinado = any("patrocinad" in linha or "sponsored" in linha for linha in linhas)
            tag_patrocinado = await card.query_selector(
                '.puis-sponsored-label-text, .s-sponsored-label-info-icon, [data-component-type="sp-sponsored-result"]'
            )
            
            if eh_patrocinado or tag_patrocinado:
                continue
            
            titulo_elemento = await card.query_selector('h2 span, h2 a span')
            preco_elemento = await card.query_selector('.a-price-whole')
            link_elemento = await card.query_selector('h2 a')
            
            if titulo_elemento and preco_elemento:
                titulo = (await titulo_elemento.inner_text()).strip()
                preco = (await preco_elemento.inner_text()).strip().replace('\n', '').replace('.', '')
                
                link_parcial = await link_elemento.get_attribute('href') if link_elemento else ""
                
                # 1. Garante que o protocolo https:// está presente (Exigência do Telegram)
                if link_parcial.startswith('http'):
                    link_completo = link_parcial
                elif link_parcial.startswith('/'):
                    link_completo = f"https://www.amazon.com.br{link_parcial}"
                else:
                    link_completo = f"https://www.amazon.com.br/{link_parcial}"
                
                # 2. Limpeza profunda: Corta o rastreamento abusivo que a Amazon coloca no "/ref=" e "?"
                link_limpo = link_completo.split("/ref=")[0].split("?")[0]
                
                titulo_escapado = html.escape(titulo)
                return f"🟧 <b>Amazon:</b> R$ {preco}\n{titulo_escapado}\n🔗 <a href='{link_limpo}'>Comprar na Amazon</a>"
            
        return "🟧 <b>Amazon:</b> ❌ Nenhum produto orgânico encontrado."
            
    except Exception as e:
        print(f"Erro interno Amazon: {e}")
        await page.screenshot(path="erro_amazon.png")
        return "🟧 <b>Amazon:</b> ❌ Não encontrado ou instável."
    finally:
        await page.close()


# --- 2. RASPAGEM DO MERCADO LIVRE ---
async def raspar_mercadolivre(contexto, produto):
    page = await contexto.new_page()
    try:
        termo = produto.replace(" ", "-")
        await page.goto(f"https://lista.mercadolivre.com.br/{termo}", timeout=30000)
        
        await page.wait_for_load_state('domcontentloaded')
        
        try:
            botao_fechar = page.locator('button[data-testid="action:understood-button"], button:has-text("Continuar sem"), button:has-text("Agora não")')
            if await botao_fechar.count() > 0:
                await botao_fechar.first.click(force=True, timeout=3000)
        except Exception:
            pass

        await page.wait_for_selector('li.ui-search-layout__item, div.poly-card, div.ui-search-result', timeout=15000)
        card = await page.query_selector('li.ui-search-layout__item, div.poly-card, div.ui-search-result')
        
        if card:
            titulo = None
            
            seletores_titulo = [
                '.poly-component__title',
                'h2.ui-search-item__title',
                'a.ui-search-link__title-card',
                'h2',
                'h3'
            ]
            
            for sel in seletores_titulo:
                el = await card.query_selector(sel)
                if el:
                    texto = (await el.inner_text()).strip()
                    if texto and len(texto) > 5 and not texto.startswith("R$"):
                        titulo = texto
                        break

            link_el = await card.query_selector('a.poly-component__title, a.ui-search-link, a[href*="mercadolivre.com.br/MLB-"], a[href*="/p/"]')
            link = await link_el.get_attribute('href') if link_el else ""
            
            if not titulo and link_el:
                attr_title = await link_el.get_attribute('title')
                if attr_title and len(attr_title.strip()) > 5:
                    titulo = attr_title.strip()

            if not titulo:
                texto_completo = await card.inner_text()
                linhas = [l.strip() for l in texto_completo.split('\n') if l.strip()]
                for l in linhas:
                    if len(l) > 10 and not any(l.startswith(prefix) for prefix in ["R$", "por ", "em ", "Frete", "Cupom"]):
                        titulo = l
                        break

            titulo = titulo if titulo else "Título indisponível"
            preco_el = await card.query_selector('.andes-money-amount__fraction')
            preco = await preco_el.inner_text() if preco_el else "Preço indisponível"
            link_limpo = link.split("?")[0] if link else ""
            
            # <-- RETORNO HTML ATUALIZADO AQUI
            titulo_escapado = html.escape(titulo)
            return f"🟨 <b>Mercado Livre:</b> R$ {preco}\n{titulo_escapado}\n🔗 <a href=\"{link_limpo}\">Comprar no Mercado Livre</a>"
        else:
            return "🟨 <b>Mercado Livre:</b> ❌ Nenhum produto encontrado."
            
    except Exception as e:
        print(f"Erro interno Mercado Livre: {e}")
        await page.screenshot(path="erro_mercadolivre.png")
        return "🟨 <b>Mercado Livre:</b> ❌ Erro ao carregar página."
    finally:
        await page.close()


# --- 3. RASPAGEM DA AMERICANAS ---
async def raspar_americanas(contexto, produto):
    page = await contexto.new_page()
    try:
        termo_formatado = produto.replace(" ", "+")
        await page.goto(f"https://www.americanas.com.br/busca/{termo_formatado}", timeout=30000)
        
        await page.wait_for_load_state('networkidle', timeout=15000)
        
        await page.evaluate('''() => {
            const modais = document.querySelectorAll('div[role="dialog"], div[class*="cookie"], div[class*="bottom-sheet"]');
            modais.forEach(el => el.remove());
        }''')
        
        await page.wait_for_selector('h3', timeout=10000)
        titulos_h3 = await page.query_selector_all('h3')
        
        if titulos_h3:
            for h3 in titulos_h3:
                texto_titulo = await h3.inner_text()
                if len(texto_titulo) > 10:
                    card = await h3.evaluate_handle('el => el.closest("a")')
                    if not card:
                        continue
                        
                    link_relativo = await card.get_attribute('href')
                    texto_card = await card.inner_text()
                    
                    preco = "Preço indisponível"
                    if "R$" in texto_card:
                        partes = texto_card.split("R$")
                        if len(partes) > 1:
                            preco = "R$ " + partes[1].split("\n")[0].strip()
                    
                    link_completo = f"https://www.americanas.com.br{link_relativo}"
                    
                    # <-- RETORNO HTML ATUALIZADO AQUI
                    titulo_escapado = html.escape(texto_titulo)
                    return f"🟥 <b>Americanas:</b> {preco}\n{titulo_escapado}\n🔗 <a href=\"{link_completo}\">Comprar na Americanas</a>"
            
        return "🟥 <b>Americanas:</b> ❌ Nenhum produto encontrado."
            
    except Exception as e:
        print(f"Erro interno Americanas: {e}")
        await page.screenshot(path="erro_americanas.png")
        return "🟥 <b>Americanas:</b> ❌ Não encontrado ou instável."
    finally:
        await page.close()


# --- ORQUESTRADOR ASSÍNCRONO ---
async def buscar_em_todas_as_lojas(produto):
    async with async_playwright() as p:
        pasta_perfil = os.path.join(os.getcwd(), "perfil_robo")
        
        contexto = await p.chromium.launch_persistent_context(
            user_data_dir=pasta_perfil,
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox"
            ],
            viewport={"width": 1920, "height": 1080},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            locale="pt-BR",
            timezone_id="America/Sao_Paulo",
            permissions=[]
        )
        
        resultados = await asyncio.gather(
            raspar_amazon(contexto, produto),
            raspar_mercadolivre(contexto, produto),
            raspar_americanas(contexto, produto)
        )
        
        await contexto.close()
        return "\n\n".join(resultados)


# --- ROTAS E HANDLERS DO TELEGRAM ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Olá! Eu sou o seu Robô Comparador de Preços. 🤖\n"
        "Digite o nome de um produto (ex: Teclado Mecânico) e farei a busca na Amazon, Mercado Livre e Americanas simultaneamente!"
    )

async def receber_mensagem(update: Update, context: ContextTypes.DEFAULT_TYPE):
    produto = update.message.text
    
    # <-- AQUI É ONDE O BOT AVISA QUE ESTÁ BUSCANDO, AGORA EM HTML
    msg = await update.message.reply_text(
        f"🔍 Disparando robôs para buscar: <b>{html.escape(produto)}</b>...\nIsso leva cerca de 10 a 15 segundos.", 
        parse_mode="HTML"
    )
    
    resultado_final = await buscar_em_todas_as_lojas(produto)
    
    # <-- AQUI É ONDE ELE ENVIA O RESULTADO FINAL DAS 3 LOJAS, AGORA EM HTML
    await msg.edit_text(text=resultado_final, parse_mode="HTML", disable_web_page_preview=True)


def main():
    if not TOKEN:
        print("❌ Erro: TELEGRAM_TOKEN não encontrado no arquivo .env")
        return

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, receber_mensagem))

    print("🤖 Bot 100% carregado e aguardando comandos no Telegram...")
    app.run_polling()

if __name__ == '__main__':
    main()