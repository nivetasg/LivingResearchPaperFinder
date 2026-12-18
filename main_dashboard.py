import re
import xml.etree.ElementTree as ET

import streamlit as st
import requests
import json
from crewai.project.crew_loader import load_crew

st.set_page_config(layout="wide", page_title="Living Research Graph Engine")


def fetch_arxiv(query, max_results=5):
    # arXiv's public Atom API — no key required
    url = "http://export.arxiv.org/api/query"
    params = {
        # require every word, otherwise arXiv matches any one of them
        "search_query": " AND ".join(f"all:{word}" for word in query.split()),
        "start": 0,
        "max_results": max_results,
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    }

    try:
        res = requests.get(url, params=params, timeout=25)
        if res.status_code != 200:
            st.warning(f"arXiv API returned status code: {res.status_code}")
            return []

        ns = {"atom": "http://www.w3.org/2005/Atom"}
        root = ET.fromstring(res.text)

        formatted_papers = []
        for entry in root.findall("atom:entry", ns):
            title = " ".join((entry.findtext("atom:title", default="", namespaces=ns) or "").split())
            summary = (entry.findtext("atom:summary", default="", namespaces=ns) or "").strip()
            published = entry.findtext("atom:published", default="", namespaces=ns) or ""
            authors = [
                (a.findtext("atom:name", default="", namespaces=ns) or "").strip()
                for a in entry.findall("atom:author", ns)
            ][:3]

            formatted_papers.append({
                "title": title or "Untitled Paper",
                "authors": authors,
                "year": published[:4] if published else "N/A",
                "citationCount": 0,  # arXiv doesn't track citation counts
                "abstract": summary[:1000],
                "source": "arXiv",
                "url": entry.findtext("atom:id", default="", namespaces=ns),
                "pdf_url": next((link.get("href") for link in entry.findall("atom:link", ns)
                                 if link.get("title") == "pdf"), None),
            })

        return formatted_papers

    except Exception as e:
        st.warning(f"arXiv connection failed: {e}")
        return []


def fetch_papers(query):
    # OpenAlex API works endpoint
    url = "https://api.openalex.org/works"
    
    query_params = {
        "search": query,
        "per_page": 8,  # default order is by relevance to the search
    }
    
    custom_headers = {"User-Agent": "LivingResearchApp/0.1"}
    
    try:
        res = requests.get(url, params=query_params, headers=custom_headers, timeout=15)
        
        if res.status_code != 200:
            st.error(f"OpenAlex API returned status code: {res.status_code}")
            return []
            
        raw_data = res.json()
        results = raw_data.get("results", [])
        
        # Format OpenAlex data structure to match what our CrewAI/Graph expects
        formatted_papers = []
        for paper in results:
            # OpenAlex abstracts are stored as an inverted index. We quickly extract text safely
            abstract_index = paper.get("abstract_inverted_index")
            abstract_text = "No abstract available."
            if abstract_index:
                # Reconstruct abstract from inverted index map
                words = [""] * (max(max(v) for v in abstract_index.values()) + 1)
                for word, positions in abstract_index.items():
                    for pos in positions:
                        words[pos] = word
                abstract_text = " ".join(words).strip()

            formatted_papers.append({
                "title": paper.get("display_name") or "Untitled Paper",
                "authors": [auth.get("author", {}).get("display_name") for auth in paper.get("authorships", [])[:3]],
                "year": paper.get("publication_year", "N/A"),
                "citationCount": paper.get("cited_by_count", 0),
                "abstract": abstract_text[:1000], # Pass a snippet to save tokens
                "source": "OpenAlex",
                "url": (paper.get("primary_location") or {}).get("landing_page_url")
                       or paper.get("doi") or paper.get("id"),
                "pdf_url": (paper.get("best_oa_location") or {}).get("pdf_url"),
            })
            
        return formatted_papers
        
    except Exception as e:
        st.error(f"OpenAlex connection failed: {e}")
        return []

def web_link(url):
    return url if url and url.startswith(("http://", "https://")) else None


def render_graph(papers, topic):
    nodes = [{"id": 0, "label": topic.upper(), "color": "#4F46E5", "size": 35}]
    edges = []
    for paper in papers:
        nodes.append({
            "id": paper["id"],
            "label": paper["title"][:25] + "...",
            "title": f"{paper['title']}\nCitations: {paper['citationCount']}\nClick to open",
            "size": max(15, min(40, 15 + paper["citationCount"] // 5)),
            "color": "#10B981",
            "url": web_link(paper["url"]),
        })
        edges.append({"from": 0, "to": paper["id"]})

    # escape "<" so a paper title can't break out of the script tag
    nodes_js = json.dumps(nodes).replace("<", "\\u003c")

    return f"""
    <script type="text/javascript" src="https://unpkg.com/vis-network@9/standalone/umd/vis-network.min.js"></script>
    <div id="canvas" style="width: 100%; height: 500px; border:1px solid #e2e8f0; border-radius:8px; background:#f8fafc;"></div>
    <script>
        const nodes = new vis.DataSet({nodes_js});
        const network = new vis.Network(document.getElementById('canvas'), {{
            nodes: nodes,
            edges: new vis.DataSet({json.dumps(edges)})
        }}, {{ nodes: {{ shape: 'dot' }}, interaction: {{ hover: true }} }});
        network.on('click', (event) => {{
            const node = event.nodes.length && nodes.get(event.nodes[0]);
            if (node && node.url) window.open(node.url, '_blank', 'noopener');
        }});
    </script>
    """


def show_papers(papers, analysis):
    st.subheader(f"Papers found ({len(papers)})")
    for paper in papers:
        notes = analysis.get(str(paper["id"]), {})
        with st.container(border=True):
            st.markdown(f"**{paper['id']}. {paper['title']}**")
            authors = ", ".join(a for a in paper["authors"] if a)
            details = [authors, str(paper["year"]), paper["source"]]
            if paper["source"] == "OpenAlex":
                details.append(f"{paper['citationCount']} citations")
            st.caption(" · ".join(d for d in details if d))
            if notes.get("summary"):
                st.write(notes["summary"])
            if notes.get("contradictions"):
                st.write(f"**Disagreements:** {notes['contradictions']}")
            with st.container(horizontal=True):
                if web_link(paper["url"]):
                    st.link_button("Read paper", paper["url"])
                if web_link(paper["pdf_url"]):
                    st.link_button("Free PDF", paper["pdf_url"])


st.title("🌐 Living Literature Review Dashboard")
topic_input = st.text_input("Enter your research topic:", "microplastics health impacts")

if st.button("Generate Living Graph", type="primary"):
    with st.spinner("Fetching data and running CrewAI..."):
        openalex_papers = fetch_papers(topic_input)
        arxiv_papers = fetch_arxiv(topic_input)

        seen_titles = set()
        papers = []
        for paper in openalex_papers + arxiv_papers:
            key = paper["title"].strip().lower()
            if key and key not in seen_titles:
                seen_titles.add(key)
                paper["id"] = len(papers) + 1
                papers.append(paper)

        if papers:
            st.components.v1.html(render_graph(papers, topic_input), height=520)

            # links are added from the source data, so the AI never handles them
            for_crew = [{k: v for k, v in p.items() if k not in ("url", "pdf_url")} for p in papers]
            analysis = {}
            try:
                crew, _default_inputs = load_crew("crew.jsonc")
                crew_output = crew.kickoff(inputs={"raw_papers_json": json.dumps(for_crew)})
                clean_text = str(crew_output).replace("```json", "").replace("```", "").strip()
                # the model sometimes writes "ID 3" instead of 3, so match on the digits
                analysis = {re.sub(r"\D", "", str(item.get("id"))): item for item in json.loads(clean_text)}
            except Exception as e:
                st.error(f"AI summaries failed, showing the papers without them: {e}")

            show_papers(papers, analysis)
        else:
            st.error("No papers found from arXiv or OpenAlex for this topic.")
