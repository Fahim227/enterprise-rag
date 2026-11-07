from typing import TypedDict, Any

from langgraph.constants import START, END
from langgraph.graph import StateGraph

from app.aws import embed
from app.aws.chat import answer
from app.config import settings
from app.db_models import ChatMessage
from app.guardrails import check_input, check_output
from app.vector import search


class State(TypedDict,total=False):
    question:str
    principle:Any # userid,role
    passages:list # related documents retrieved
    answer:str # response by LLM
    source:list # sources uses to gen answer
    status:str # guardrails status
    history:list[ChatMessage] # previous conversation history retrieved from postgresql from chat_history


def guard(state:State):
    return {
        "question": check_input(state["question"])
    }

def retrieve(state:State):
    p = state['principle']
    prior_questions=[m.content for m in state.get('history',[]) if m.role=='user']
    query = (
        prior_questions[-1] + '\nFollow-up: ' + state['question']
    ) if prior_questions else state["question"]
    query_vector = embed(query)

    hits = search(p.tenant,query_vector,p.groups,p.subjects)
    hits = [h for h in hits if h['score'] >= settings().min_relevance]
    sources = [
        {'index': i + 1, 'document_id': h['metadata'].get('document_id', ''), 'title': h['metadata'].get('title', ''),
         'page': h['metadata'].get('page', 1), 'excerpt': h['metadata'].get('text', '')[:320]} for i, h in
        enumerate(hits)]
    return {'passages': hits, 'sources': sources}

# this is route if the state has passages then route to generate function, no_evidence otherwise
def route(state:State):
    return  'generate' if state['passages'] else 'no_evidence'

def no_evidence(state:State):
    return {
        'answer':'I could not find supporting evidence in documents you are authorized to access.','status':'no_evidence'
    }

def generate(state:State):
    evidence = '\n\n'.join(
        f'[{i + 1}] {h["metadata"].get("title", "Document")}, page {h["metadata"].get("page", 1)}: {h["metadata"].get("text", "")}'
        for i,h in enumerate(state['passages'])
    )
    return  {'answer': answer(state['question'],evidence,state.get('history',[])),'status':'answered'}

def validate(state):
    return {
        'answer': check_output(state['answer'])
    }

def make_graph():
    graph = StateGraph(State)
    node_list = [('guard',guard),('retrieve',retrieve),('route',route),('no_evidence',no_evidence),('generate',generate),('validate',validate)]
    for name,fn in node_list:
        graph.add_node(name,fn)
    graph.add_edge(START,'guard')
    graph.add_edge('guard','retrieve')
    graph.add_conditional_edges('retrieve', route, {'generate': 'generate', 'no_evidence': 'no_evidence'})
    graph.add_edge('generate','validate')
    graph.add_edge('validate',END)
    graph.add_edge('no_evidence', END)
    return  graph.compile()

graph=make_graph()

def chat(principle,question,history=None):
    request = {
        'principle':principle,
        'question':question,
        'history': history or []
    }
    result = graph.invoke(request)
    return {
        'answer': result['answer'],
        'sources': result.get('sources',[]),
        'status': result.get('status','answered')
    }