import axios from 'axios'
// 统一 Axios 实例：后续所有 API 函数共享超时和请求配置。
export const http=axios.create({timeout:30000})
export interface Conversation {id:string;title:string;created_at:string;updated_at:string}
export interface ChatMessage {id:number;conversation_id:string;role:string;content:string;created_at:string}
export interface OfficeEvent {id:number;conversation_id:string;run_id:string;event_type:string;message:string;created_at:string}
export interface OutputFile {filename:string;size:number}
export async function getConversations(){return (await http.get<Conversation[]>('/api/conversations')).data}
export async function createConversation(){return (await http.post<Conversation>('/api/conversations')).data}
export async function deleteConversation(id:string){return (await http.delete<{deleted:boolean;conversation_id:string}>(`/api/conversations/${id}`)).data}
export async function getConversation(id:string){return (await http.get(`/api/conversations/${id}`)).data}
export async function getMessages(id:string){return (await http.get<ChatMessage[]>(`/api/conversations/${id}/messages`)).data}
export interface RunInfo {id:string;conversation_id:string;user_prompt:string;status:string;result_text:string;error_text:string;created_at:string;updated_at:string}
export async function getLatestRun(id:string){return (await http.get<RunInfo|null>(`/api/conversations/${id}/runs/latest`)).data}
export async function getOutputs(id:string){return (await http.get<OutputFile[]>(`/api/conversations/${id}/files`)).data}
// 使用 FormData 同时传 prompt 和多个文件，对应后端 multipart/form-data。
export async function sendMessage(id:string,prompt:string,files:File[]){const form=new FormData();form.append('prompt',prompt);files.forEach(f=>form.append('files',f));return (await http.post(`/api/conversations/${id}/messages`,form)).data}
export const downloadUrl=(id:string,name:string)=>`/api/conversations/${id}/download/${encodeURIComponent(name)}`

export interface Approval {id:string;run_id:string;payload:any;status:string;created_at:string}
export async function getPendingApprovals(id:string){return (await http.get<Approval[]>(`/api/conversations/${id}/approvals`)).data}
// 将明确的人类审批决定提交给后端，不由模型自行批准。
export async function decideApproval(cid:string,approvalId:string,decision:'approve'|'reject',reason=''){return (await http.post(`/api/conversations/${cid}/approvals/${approvalId}`,{decision,reason})).data}


export interface HealthInfo {status:string;mode:'demo'|'deepagents';continuous_conversation:boolean}
export async function getHealth(){return (await http.get<HealthInfo>('/api/health')).data}
