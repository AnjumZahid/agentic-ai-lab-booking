import type {Metadata} from 'next';
import './globals.css';
export const metadata:Metadata={title:'LabFlow AI | Intelligent laboratory booking',description:'Document-grounded AI and real-time laboratory appointments.'};
export default function Layout({children}:{children:React.ReactNode}){return <html lang="en"><body>{children}</body></html>}
