import os
import asyncio
import html  # <-- Biblioteca nativa do Python adicionada aqui
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from playwright.async_api import async_playwright
import urllib.parse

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


# --- 2. RASPAGEM DO BUSCAPÉ (VIA SCRAPER API) ---
async def raspar_buscape(contexto, produto):
    page = await contexto.new_page()
    try:
        termo_formatado = urllib.parse.quote(produto.strip())
        url_alvo = f"https://www.buscape.com.br/search?q={termo_formatado}"
        
        # Codifica a URL para o ScraperAPI
        url_alvo_codificada = urllib.parse.quote(url_alvo, safe='')
        
        scraper_key = os.getenv("SCRAPERAPI_KEY")
        if not scraper_key:
            return "🟢 <b>Buscapé:</b> ❌ SCRAPERAPI_KEY não configurada no .env"

        # Chamada super leve: IP do Brasil, sem renderização pesada
        url_scraper = f"http://api.scraperapi.com/?api_key={scraper_key}&url={url_alvo_codificada}&country_code=br"
        
        resposta = await contexto.request.get(url_scraper, timeout=45000)
        
        if not resposta.ok:
            return f"🟢 <b>Buscapé:</b> ❌ Erro no proxy (HTTP {resposta.status})."
            
        html_retornado = await resposta.text()
        
        # Injeta o HTML retornado no Playwright
        await page.set_content(html_retornado)
        
        # O Buscapé costuma usar <h2> para o título dos produtos na lista principal
        await page.wait_for_selector('h2', timeout=15000)
        titulos = await page.query_selector_all('h2')
        
        for h2 in titulos:
            titulo_texto = (await h2.inner_text()).strip()
            
            # Filtra sujeiras ou títulos minúsculos
            if len(titulo_texto) < 10:
                continue
                
            # Sobe 3 níveis no HTML para pegar o "card" inteiro que contém esse título
            card = await h2.evaluate_handle('''node => {
                let curr = node;
                for(let i=0; i<3; i++) {
                    if(curr.parentElement) curr = curr.parentElement;
                }
                return curr;
            }''')
            
            texto_card = await card.inner_text()
            
            # Valida se realmente é um card de produto (tem R$)
            if "R$" in texto_card:
                linhas = [l.strip() for l in texto_card.split('\n') if l.strip()]
                preco = "Preço indisponível"
                
                for linha in linhas:
                    if "R$" in linha:
                        preco = linha
                        break
                        
                link_elemento = await card.query_selector('a')
                link_limpo = "https://www.buscape.com.br"
                
                if link_elemento:
                    link_parcial = await link_elemento.get_attribute('href')
                    if link_parcial:
                        if link_parcial.startswith('http'):
                            link_limpo = link_parcial.split("?")[0]
                        else:
                            link_limpo = f"https://www.buscape.com.br{link_parcial}".split("?")[0]
                            
                titulo_escapado = html.escape(titulo_texto)
                return f"🟢 <b>Buscapé:</b> {preco}\n{titulo_escapado}\n🔗 <a href='{link_limpo}'>Ver no Buscapé</a>"
                
        return "🟢 <b>Buscapé:</b> ❌ Nenhum produto encontrado."
        
    except Exception as e:
        print(f"Erro interno Buscapé: {e}")
        # Mantemos o print de segurança caso o layout mude!
        await page.screenshot(path="erro_buscape.png", full_page=True)
        return "🟢 <b>Buscapé:</b> ❌ Falha na consulta."
    finally:
        await page.close()
# --- 3. RASPAGEM DA AMERICANAS ---
async def raspar_americanas(contexto, produto):
    page = await contexto.new_page()
    try:
        termo_formatado = produto.replace(" ", "+")
        await page.goto(f"https://www.americanas.com.br/busca/{termo_formatado}", timeout=30000)
        
        # Fecha pop-ups e banners de cookies
        await page.evaluate('''() => {
            const modais = document.querySelectorAll('div[role="dialog"], div[class*="cookie"], div[class*="bottom-sheet"]');
            modais.forEach(el => el.remove());
        }''')
        
        await page.wait_for_selector('h3', timeout=15000)
        titulos_h3 = await page.query_selector_all('h3')
        
        if titulos_h3:
            for h3 in titulos_h3:
                titulo_texto = (await h3.inner_text()).strip()
                
                # Ignora h3 que sejam vazios ou irrelevantes
                if len(titulo_texto) < 5:
                    continue
                    
                # O Truque Ninja: Sobe 4 níveis no HTML para pegar a caixa inteira do produto
                dados_card = await h3.evaluate('''el => {
                    let curr = el;
                    for(let i=0; i<4; i++) {
                        if(curr.parentElement) curr = curr.parentElement;
                    }
                    
                    // Caça o primeiro link que existir dentro dessa caixa
                    const a = curr.querySelector("a");
                    
                    return {
                        texto_completo: curr.innerText,
                        href: a ? a.getAttribute("href") : null
                    };
                }''')
                
                if not dados_card or not dados_card['href']:
                    continue
                    
                texto_card = dados_card['texto_completo']
                link_relativo = dados_card['href']
                
                # Agora sim, validamos se o card INTEIRO contém o preço
                if "R$" in texto_card:
                    linhas = [l.strip() for l in texto_card.split('\n') if l.strip()]
                    
                    preco = "Preço indisponível"
                    for linha in linhas:
                        if "R$" in linha:
                            preco = linha
                            break
                    
                    # Garante que o link está formatado corretamente
                    if link_relativo.startswith('http'):
                        link_completo = link_relativo
                    else:
                        link_completo = f"https://www.americanas.com.br{link_relativo}"
                        
                    titulo_escapado = html.escape(titulo_texto)
                    return f"🟥 <b>Americanas:</b> {preco}\n{titulo_escapado}\n🔗 <a href=\"{link_completo}\">Comprar na Americanas</a>"
        
        return "🟥 <b>Americanas:</b> ❌ Nenhum produto encontrado."
            
    except Exception as e:
        print(f"Erro interno Americanas: {e}")
        # Mantém o print de segurança caso mude o layout
        await page.screenshot(path="erro_americanas.png", full_page=True)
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
            raspar_buscape(contexto, produto),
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
